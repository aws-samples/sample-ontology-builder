"""Definitions a document makes of what each thing's rows elsewhere come to, where it is one of two
that are enough or what the classes are told by (core.query.held, definition table held.anew): each
is placed as the same question written by hand, by the rows of the days the question says beside its
id, and one told anew of each month by those of the month a row is read by. Every number here was
counted by hand (test_plan_thing_rows). Synthetic data."""

import json
from collections.abc import Callable
from datetime import date
from typing import Any

import pytest
from oracle.engine import differ
from pydantic import ValidationError
from test_held_mint import mint
from test_held_things import term
from test_plan_thing_rows import (
    APRIL,
    BEDS,
    CLASSES,
    EITHER,
    HUTS,
    IN_THE_SOUTH,
    IS_PAID,
    KNOWN,
    MARCH,
    PAID,
    ROWS,
    STAYS,
    asked,
    counted,
    day,
    of_hut,
    paid_share,
    tree,
)

from core.query import document_calculation as dc
from core.query.class_rows import each_class, number_places, of_two
from core.query.held import HeldDefinition, class_id, reference
from core.query.plan import compile_plan
from core.query.plan.errors import Unsupported
from core.query.plan.held import (
    Altered,
    canonical,
    collapsed,
    hand_written,
    placed,
    referenced,
    rows_kept,
    tagged,
)
from core.query.refusals import KO, to_person
from core.query.spec import Dimension, Measure, Period, QuerySpec, RelativePeriod
from core.query.spec_attempt import read_held


def each_told(node: Any, told: Callable[[dict], dict]) -> Any:
    """A condition with what it asks of each hut as `told` has it."""
    if isinstance(node, list):
        return [each_told(x, told) for x in node]
    if not isinstance(node, dict):
        return node
    if "thing_rows" in node:
        return {"thing_rows": told(node["thing_rows"])}
    return {name: each_told(x, told) for name, x in node.items()}


def of_days_unsaid(node: dict) -> dict:
    """Its document says nothing of which days the stays are of."""
    return each_told(node, lambda r: {k: v for k, v in r.items() if k != "within"})


def of_each_month(node: dict, grain: str = "month") -> dict:
    """Its document tells it anew each month."""
    anew = {"date": "slept_on", "grain": grain, "after": 0}
    return each_told(of_days_unsaid(node), lambda r: r | anew)


def held(id_: str, term: str, **parts) -> HeldDefinition:
    said = {"id": f"doc:{id_ * 8}", "term": term, "words": term, "table": HUTS, "whole": True}
    return HeldDefinition.model_validate(said | parts)


def classes(id_: str, term: str, *branches: tuple[str, dict], rest: str | None = None):
    labels = {"branches": [{"label": n, "when": w} for n, w in branches], "otherwise": rest}
    return held(id_, term, kind="classes", labels=labels)


FEW, GOOD, _ = CLASSES
# "A hut is lively with four stays or more, or with ten beds or more."
LIVELY = held("a", "lively", kind="condition", condition=of_days_unsaid(EITHER))
# "Of fewer than two stays, few; half of them paid or more, good; the others, poor."
MOOD = classes("b", "mood", *((n, of_days_unsaid(w)) for n, w in (FEW, GOOD)), rest="poor")
# The same, told anew each month.
MONTHLY = classes(
    "c", "mood of the month", *((n, of_each_month(w)) for n, w in (FEW, GOOD)), rest="poor"
)
# "Full: ten beds or more. Half full: five or more."
FILLED = classes(
    "d", "filled", ("full", of_hut(">=", 10, BEDS)), ("half", of_hut(">=", 5, BEDS)), rest="low"
)
NUMBERS = number_places(KNOWN)
HELD = {x.id: x for d in (LIVELY, MOOD, MONTHLY, FILLED) for x in [d, *each_class(d, NUMBERS)]}
IN_MARCH = Period(start="2026-03-01", end="2026-03-31")
SINCE = {
    "rows": {"table": HUTS, "column": "built_on", "op": ">=", "value": "2026-03-01"},
    "says": "from 1 March 2026",
}
MONTHS = Dimension(table=STAYS, column="slept_on", label="month", time_grain="month")
A_HUT = Measure(table=STAYS, column="hut_id", aggregation="count_distinct", label="huts")


def of(d: HeldDefinition | str, **said) -> dict:
    return {"definition": d if isinstance(d, str) else d.id, **said}


def by(d: HeldDefinition, rows: str, **said) -> Dimension:
    return Dimension.model_validate({"table": rows, "label": "class", **of(d, **said)})


def answered(spec: QuerySpec, known=None) -> dict | list:
    """The rows of the spec with its definitions placed, as the interpreter has them."""
    out = differ(KNOWN, spec, ROWS, held=known or HELD)
    assert out.kind == "match", (out.kind, out.detail, out.refusal, out.undefined)
    one = len(spec.dimensions) == 1 and len(spec.measures) == 1
    return dict(out.actual) if one else sorted(out.actual, key=str)


def sql(spec: QuerySpec) -> str:
    return compile_plan(KNOWN, spec).sql


def test_a_word_of_either_of_two_numbers_is_the_condition_written_by_hand():
    found = placed(asked(HUTS, of(LIVELY)), HELD)
    assert not (found.sent_back() or found.undated or found.altered)
    assert sql(found.spec) == sql(asked(HUTS, EITHER))
    assert answered(asked(HUTS, of(LIVELY))) == [(2,)]  # huts 1 and 3
    assert answered(asked(STAYS, of(LIVELY))) == [(5,)]
    assert answered(asked(HUTS, {"none_of": [of(LIVELY)]})) == [(3,)]
    assert answered(asked(HUTS, {"any_of": [of(LIVELY), IN_THE_SOUTH]})) == [(4,)]
    alone = Measure(table=STAYS, aggregation="count", label="n", filters=[tree(**of(LIVELY))])
    every = Measure(table=STAYS, aggregation="count", label="all")
    assert answered(asked(STAYS, measures=[every, alone])) == [(10, 5)]


# In March hut 1 had three stays, twelve beds; hut 2 one of two; in all days hut 1 is lively still.
@pytest.mark.parametrize(
    ("within", "lively", "moods"),
    [
        ("question", 3, {"few": 1, "good": 3, None: 1}),
        ("ever", 3, {"good": 3, "poor": 1, None: 1}),
    ],
)
def test_a_question_of_days_says_whether_the_rows_are_of_them(within, lively, moods):
    kept = asked(STAYS, of(LIVELY, within=within), period=IN_MARCH)
    assert answered(kept) == [(lively,)]
    divided = asked(STAYS, dimensions=[by(MOOD, STAYS, within=within)], period=IN_MARCH)
    assert answered(divided) == moods
    [level] = placed(divided, HELD).spec.dimensions
    assert {b.when.thing_rows.within for b in level.labels.branches} == {within}


@pytest.mark.parametrize("days", [{"period": IN_MARCH}, {"dimensions": [MONTHS]}])
def test_which_rows_a_question_of_days_means_is_asked_never_chosen(days):
    found = placed(asked(STAYS, of(LIVELY), **days), HELD)
    assert found.undated == (LIVELY.id,)
    assert found.spec == asked(STAYS, of(LIVELY), **days)
    assert '"within"' in found.repair(HELD) and "time_grain" not in found.repair(HELD)
    inside = {"dimensions": [*days.get("dimensions", []), by(MOOD, STAYS)]}
    assert placed(asked(STAYS, **days | inside), HELD).undated == (MOOD.id,)
    few = of(class_id(MOOD.id, "few"))
    assert placed(asked(STAYS, few, **days), HELD).undated == (class_id(MOOD.id, "few"),)
    out = differ(KNOWN, asked(STAYS, few, **days), ROWS, held=HELD)
    assert (out.kind, out.undefined) == ("refused_both", "held.rows_undated")


# The days of March said of the stays counted, by anything but a period.
MARCH_NIGHTS = {
    "table": STAYS, "column": "slept_on", "op": "between", "value": ["2026-03-01", "2026-03-31"],
}  # fmt: skip
IN_ITS_NIGHTS = {"all_of": [MARCH_NIGHTS]}
SOON = {  # in the nine days after its hut was built
    "column": {"table": STAYS, "column": "slept_on"},
    "anchor": {"table": HUTS, "column": "built_on"},
    "end_days": 9,
}


def of_march(*filters: dict, **said) -> Measure:
    kept = [tree(**c) for c in filters]
    return Measure(table=STAYS, aggregation="count", label="n", filters=kept, **said)


@pytest.mark.parametrize(
    "spec",
    [
        lambda w: asked(STAYS, {"any_of": [w, MARCH_NIGHTS]}),
        lambda w: asked(STAYS, measures=[of_march(w, IN_ITS_NIGHTS)]),
        lambda w: asked(STAYS, w, measures=[of_march(), of_march(IN_ITS_NIGHTS)]),
        lambda w: asked(STAYS, w, windows=[SOON]),
        lambda w: asked(STAYS, w, measures=[of_march(window=SOON)]),
        lambda w: asked(STAYS, w, rows_in=[{"table": STAYS, "filters": [MARCH_NIGHTS]}]),
    ],
    ids=["either", "figure", "one figure", "window", "its window", "rows elsewhere"],
)
def test_the_question_s_days_are_its_period_s_and_no_condition_s(spec):
    """'Huts lively in March, among March's stays', its days written as a condition: the stays that
    tell a hut were read of every day, and hut 1's word was that of all its stays. They are another
    path's to read; what is told by every day whatever the question asks stands."""
    lively = of(LIVELY, within="question")
    with pytest.raises(Unsupported) as refused:
        placed(spec(lively), HELD, snapshot=KNOWN)
    assert refused.value.code == "plan.unplanned"
    out = differ(KNOWN, spec(lively), ROWS, held=HELD)
    assert (out.kind, out.undefined) == ("uncovered", "days.said_elsewhere")
    assert not placed(spec(of(LIVELY, within="ever")), HELD).sent_back()


def test_days_the_question_s_conditions_say_as_a_period_does_are_its_days():
    """March's stays of the huts lively in March: hut 1's word is that of its stays of the month."""
    lively = of(LIVELY, within="question")
    for more in ({}, {"dimensions": [MONTHS]}):
        by_conditions = answered(asked(STAYS, lively, IN_ITS_NIGHTS, **more))
        assert by_conditions == answered(asked(STAYS, lively, period=IN_MARCH, **more))
    assert answered(asked(STAYS, lively, IN_ITS_NIGHTS)) == [(3,)]
    # Which days are the plan's to say, by what it knows of the dates.
    with pytest.raises(Unsupported):
        placed(asked(STAYS, lively, IN_ITS_NIGHTS), HELD)


def test_a_class_told_by_the_question_s_days_is_of_the_days_its_conditions_say():
    split = asked(STAYS, IN_ITS_NIGHTS, dimensions=[by(MOOD, STAYS, within="question")])
    in_march = asked(STAYS, dimensions=[by(MOOD, STAYS, within="question")], period=IN_MARCH)
    assert answered(split) == answered(in_march)
    # Of days of no first, a condition's alone.
    until = {"all_of": [MARCH_NIGHTS | {"op": "<=", "value": "2026-03-31"}]}
    with pytest.raises(Unsupported):
        placed(asked(STAYS, until, dimensions=split.dimensions), HELD, snapshot=KNOWN)
    ever = asked(STAYS, IN_ITS_NIGHTS, dimensions=[by(MOOD, STAYS, within="ever")])
    assert answered(ever) == {"good": 3, "poor": 1, None: 1}


NIGHT = {"table": STAYS, "column": "slept_on"}
# "Late: slept from 10 March on." "The thaw: the nights of 2 to 30 April." "The last stay of a hut."
LATE, THAW, LAST = (
    held(id_, term, kind="condition", condition=when).model_copy(update={"table": STAYS})
    for id_, term, when in (
        ("e", "late", {"all_of": [NIGHT | {"op": ">=", "value": "2026-03-10"}]}),
        (
            "f",
            "the thaw",
            {"all_of": [NIGHT | {"op": "between", "value": ["2026-04-02", "2026-04-30"]}]},
        ),
        ("9", "last stay", {"one_row": {"table": STAYS, "each": ["hut_id"], "by": "slept_on"}}),
    )
)
OF_DAYS = HELD | {d.id: d for d in (LATE, THAW, LAST)}
BEFORE = Measure(label="before", derive={"op": "previous", "of": 0})


def test_the_days_a_definition_says_are_its_own_and_none_of_the_question_s():
    """They say which stays are meant, of the month before too: of March's five, two were late."""
    by_month = {"dimensions": [MONTHS], "measures": [counted(STAYS), BEFORE]}
    april = {"start": "2026-04-01", "end": "2026-04-30"}
    in_april = {"all_of": [NIGHT | {"op": "between", "value": list(april.values())}]}
    late = answered(asked(STAYS, of(LATE), in_april, **by_month), OF_DAYS)
    assert late == [(date(2026, 4, 1), 3, 2)]
    assert late == answered(asked(STAYS, of(LATE), period=april, **by_month), OF_DAYS)
    # The thaw began in April: there is none of the month before to tell.
    thaw = answered(asked(STAYS, of(THAW), **by_month), OF_DAYS)
    assert thaw == [(date(2026, 4, 1), 2, None)]


def test_a_definition_is_not_told_by_days_another_beside_it_leaves_conditions():
    """The last stay of each hut is picked before its days are asked: no period says March so, and
    the stays that tell a hut would be those of every day."""
    spec = asked(STAYS, of(LIVELY, within="question"), of(LAST), IN_ITS_NIGHTS)
    with pytest.raises(Unsupported) as refused:
        placed(spec, OF_DAYS, snapshot=KNOWN)
    assert refused.value.code == "plan.unplanned"
    out = differ(KNOWN, spec, ROWS, held=OF_DAYS)
    assert (out.kind, out.undefined) == ("uncovered", "days.said_elsewhere")
    ever = asked(STAYS, of(LIVELY, within="ever"), of(LAST), IN_ITS_NIGHTS)
    assert answered(ever, OF_DAYS) == [(0,)]  # hut 1's was in April


def test_a_period_beside_a_condition_of_days_is_the_question_s_still():
    kept = asked(STAYS, of(LIVELY, within="question"), IN_ITS_NIGHTS, period=IN_MARCH)
    assert answered(kept) == [(3,)]
    # And one named by where today stands in it, which is read as its days once this is placed.
    last = RelativePeriod(relative="last_month")
    for more in ({}, {"period": None}):
        spec = asked(STAYS, of(LIVELY, within="question"), period_relative=last, **more)
        assert placed(spec, HELD).spec.period_relative == last


def test_what_a_spec_gets_wrong_is_told_before_its_days_are_another_path_s():
    """An id no definition has is sent back, as the writer can put it right."""
    spec = asked(STAYS, of(LIVELY, within="question"), of("doc:nowhere"), IN_ITS_NIGHTS)
    assert placed(spec, HELD).unknown == ("doc:nowhere",)


@pytest.mark.parametrize("d", [MOOD, FILLED])
def test_the_rows_of_one_class_are_those_the_breakdown_calls_so(d):
    """Of the stays the two of no hut are of none of them."""
    for rows in (HUTS, STAYS):
        said = answered(asked(rows, dimensions=[by(d, rows)]))
        for name in [*(b.label for b in d.labels.branches), d.labels.otherwise]:
            assert answered(asked(rows, of(class_id(d.id, name)))) == [(said.get(name, 0),)]


def test_a_class_is_said_by_the_limits_it_has():
    """ "Half full" is of five beds or more and of fewer than ten, as a person reads it."""
    half = HELD[class_id(FILLED.id, "half")].condition
    limits = {(x.thing_rows.having.op, x.thing_rows.having.value) for x in half.all_of}
    assert limits == {(">=", 5), ("<", 10)}
    # What is left is of those of no stay too, whose beds are no number.
    assert HELD[class_id(FILLED.id, "low")].condition.none_of
    assert answered(asked(HUTS, dimensions=[by(FILLED, HUTS)])) == {"full": 2, "half": 1, "low": 2}


def test_one_told_anew_each_month_is_of_the_month_a_row_is_read_by():
    in_march = asked(STAYS, dimensions=[by(MONTHLY, STAYS)], period=IN_MARCH)
    assert answered(in_march) == {"few": 1, "good": 3, None: 1}
    every_month = asked(STAYS, dimensions=[MONTHS, by(MONTHLY, STAYS)])
    march, april = day(MARCH, 1), day(APRIL, 1)
    assert answered(every_month) == [
        (None, None, 2),
        (march, "few", 1),
        (march, "good", 3),
        (march, None, 1),
        (april, "few", 1),
        (april, "poor", 2),
    ]
    good = asked(STAYS, of(class_id(MONTHLY.id, "good")), measures=[A_HUT], period=IN_MARCH)
    assert answered(good) == [(1,)]


@pytest.mark.parametrize("told", ["breakdown", "class"])
def test_one_told_anew_asks_which_month(told):
    """A question that names no day says of no month which: it is asked, and never all of them."""
    one = class_id(MONTHLY.id, "good")
    spec = (
        asked(STAYS, dimensions=[by(MONTHLY, STAYS)])
        if told == "breakdown"
        else asked(STAYS, of(one))
    )
    found = placed(spec, HELD)
    assert found.undated == ((MONTHLY.id if told == "breakdown" else one),)
    assert found.spec == spec
    said = found.repair(HELD)
    assert "[held.rows_undated]" in said and "time_grain" in said and '"within"' not in said
    out = differ(KNOWN, spec, ROWS, held=HELD)
    assert (out.kind, out.undefined) == ("refused_both", "held.rows_undated")


def shown(*definitions: HeldDefinition):
    return KNOWN.model_copy(update={"terms": [term(d) for d in definitions]})


def left_to_say(d: HeldDefinition, spec: QuerySpec) -> tuple[str, list[str]]:
    """What a person is told of a question that leaves unsaid which days `d` is told by, sent back
    to its writer once: the code, and its words in each language."""
    first = read_held(shown(d), spec, "how many stays", may_send_back=True)
    assert "[held.rows_undated]" in first.correction and first.refused is None
    code, params = read_held(shown(d), spec, "how many stays", may_send_back=False).refused
    said = [KO[code].format(**params), *(to_person(code, params, x) for x in ("en", "ja"))]
    assert params == {"term": d.term} and all(d.term in x for x in said)
    assert not any(name in x for x in said for name in ("stays", "slept_on", "\u2014"))
    return code, said


def test_a_person_is_asked_which_days_by_the_word_and_by_no_table_s_name():
    code, said = left_to_say(LIVELY, asked(STAYS, of(LIVELY), period=IN_MARCH))
    assert code == "held.rows_undated"
    either = (
        ("기간의 기록만", "모든 기록"),
        ("period only", "all of them"),
        ("期間内の", "すべての"),
    )
    assert all(
        one in text and other in text for text, (one, other) in zip(said, either, strict=True)
    )


@pytest.mark.parametrize(
    "grain, each, which",
    [
        ("day", ("날마다", "each day", "日ごと"), ("어느 날인지", "which day", "どの日か")),
        ("week", ("주마다", "each week", "週ごと"), ("어느 주인지", "which week", "どの週か")),
        ("month", ("달마다", "each month", "月ごと"), ("어느 달인지", "which month", "どの月か")),
    ],
)
def test_a_person_is_asked_which_day_week_or_month_of_a_word_told_anew_of_each(grain, each, which):
    told = classes("e", "mood", *((n, of_each_month(w, grain)) for n, w in (FEW, GOOD)), rest="x")
    code, said = left_to_say(told, asked(STAYS, dimensions=[by(told, STAYS)]))
    assert code == f"held.anew_{grain}"
    for text, anew, asks in zip(said, each, which, strict=True):
        assert anew in text and asks in text


def test_a_person_s_own_word_is_not_offered_one_told_by_the_rows_of_each_among_others():
    roomy = held("e", "roomy", kind="condition", condition=IN_THE_SOUTH)
    _, request = mint(
        "lively, with over 60 beds", {"meaning": "m"}, snap=shown(LIVELY, FILLED, roomy)
    )
    offered = json.loads(request["messages"][0]["content"][0]["text"])["held"]
    assert [x["id"] for x in offered] == [roomy.id]


def test_the_day_a_hut_was_built_is_no_month_it_was_told_of():
    """Counting the huts themselves has no month to ask: another path is asked."""
    out = differ(
        KNOWN, asked(HUTS, dimensions=[by(MONTHLY, HUTS)], period=IN_MARCH), ROWS, held=HELD
    )
    assert (out.kind, out.undefined) == ("unplanned", "plan.unplanned")


def test_one_that_says_its_days_takes_no_others():
    beside = asked(STAYS, of(class_id(FILLED.id, "full"), within="ever"), period=IN_MARCH)
    altered = placed(beside, HELD).altered
    assert altered == (Altered(class_id(FILLED.id, "full"), "filters[0]", ("within",)),)
    divided = asked(STAYS, dimensions=[by(MONTHLY, STAYS, within="question")], period=IN_MARCH)
    assert placed(divided, HELD).altered == (Altered(MONTHLY.id, "dimensions[0]", ("within",)),)
    for spec in (beside, divided):
        out = differ(KNOWN, spec, ROWS, held=HELD)
        assert (out.kind, out.undefined) == ("refused_both", "held.altered")


def test_a_placed_spec_is_taken_out_again_to_what_was_written():
    written = asked(
        STAYS,
        of(LIVELY, within="ever"),
        dimensions=[by(MOOD, STAYS, within="question"), MONTHS],
        period=IN_MARCH,
    )
    found = placed(written, HELD)
    assert not (found.undated or found.altered)
    assert collapsed(found.spec) == written
    assert placed(found.spec, HELD).spec == found.spec
    assert set(tagged(found.spec)) == {LIVELY.tag(), MOOD.tag()}
    assert referenced(found.spec) == [MOOD.id, LIVELY.id]
    assert rows_kept(found.spec) == [LIVELY.id]
    # Asked again of no day, the days said beside one stay as they were said.
    again = found.spec.model_copy(update={"period": None, "dimensions": found.spec.dimensions[:1]})
    assert placed(again, HELD).spec.filters == found.spec.filters


def test_what_all_of_it_holds_and_either_of_two_stand_together():
    """ "In the south, with a stay unpaid, and with three stays or more or ten beds": of all days,
    or of those asked."""
    unpaid = {"table": STAYS, "column": "paid", "op": "=", "value": "n"}
    either = {"any_of": [of_hut(">=", 3), of_hut(">=", 10, BEDS)]}
    both = held(
        "e",
        "full south",
        kind="condition",
        condition={"all_of": [IN_THE_SOUTH, of_days_unsaid(either)]},
        rows_in=[{"table": STAYS, "filters": [unpaid]}],
    )
    known = {both.id: both}
    assert answered(asked(HUTS, of(both)), known) == [(1,)]  # hut 2
    said = asked(STAYS, of(both), period=Period(start="2026-04-01", end="2026-04-30"))
    assert placed(said, known).undated == (both.id,)
    in_april, ever = (
        asked(STAYS, of(both, within=w), period=said.period) for w in ("question", "ever")
    )
    assert answered(in_april, known) == [(0,)]  # two stays of six beds
    assert answered(ever, known) == [(2,)]


def test_what_another_definition_is_told_by_says_of_no_days():
    """A word of a word: which days the inner one's stays are of has no place to be said."""
    outer = held(
        "f", "lively south", kind="condition", condition={"all_of": [IN_THE_SOUTH, of(LIVELY)]}
    )
    with pytest.raises(Unsupported):
        placed(asked(HUTS, of(outer)), HELD | {outer.id: outer})
    full = of(class_id(FILLED.id, "full"))
    said = held("f", "full south", kind="condition", condition={"any_of": [IN_THE_SOUTH, full]})
    assert answered(asked(HUTS, of(said)), HELD | {said.id: said}) == [(4,)]


def test_what_a_question_writes_by_hand_is_its_own():
    """Not held to what each thing's rows come to: a question divides them its own way."""
    spec = asked(HUTS, of_hut(">=", 3))
    found = hand_written(spec, HELD, "huts of three stays or more, lively or not")
    assert found.spec == spec and not found.unequal


def test_two_numbers_of_a_thing_are_two_conditions():
    one, other = tree(**of_hut(">=", 3)), tree(**of_hut(">=", 4))
    assert canonical(one) == canonical(tree(**of_hut(">=", 3))) != canonical(other)


def test_two_classes_by_one_number_never_meet_and_by_two_numbers_may():
    apart = (("low", paid_share("<", 50)), ("high", paid_share(">=", 50)))
    assert not of_two(classes("d", "share", *apart).labels, NUMBERS)
    may = (("many", of_hut(">=", 3)), ("high", paid_share(">=", 50)))
    assert of_two(classes("d", "mixed", *may).labels, NUMBERS)


def fewer(limit: int) -> dict:
    """The huts of fewer stays, those of none among them."""
    return each_told(of_hut(">=", limit), lambda r: r | {"present": False})


@pytest.mark.parametrize(
    ("first", "later", "told"),
    [
        (fewer(4), of_hut(">=", 4), True),
        (of_hut(">=", 4), fewer(4), True),
        (fewer(4), {"all_of": [of_hut(">=", 4), of_hut(">=", 5, BEDS)]}, True),
        # Down a scale, a class is what the ones before it leave.
        (fewer(2), fewer(4), True),
        # Of three stays both are so.
        (fewer(4), of_hut(">=", 3), False),
        (fewer(4), of_hut(">=", 5, BEDS), False),
        # None is left for the later one.
        (fewer(4), fewer(2), False),
    ],
)
def test_a_thing_of_fewer_rows_is_never_one_of_as_many(first, later, told):
    """Those of no row at all among it."""

    def many(*said: dict) -> int:
        [(n,)] = answered(asked(HUTS, *said))
        return n

    both = many(first, later)
    assert (both in (0, many(first)) and both < many(later)) is told
    d = classes("d", "told", ("one", first), ("other", later))
    assert bool(of_two(d.labels, NUMBERS)) is not told


def stay(column: str, op: str, value: str) -> dict:
    return {"table": STAYS, "column": column, "op": op, "value": value}


# Of a hut's stays of three beds or more, half are paid or more: as a share of them, and as what is
# left of the paid ones less half of those.
LARGE = {"aggregation": "count", "filters": [stay("beds", ">=", "3")]}
SHARE = {"op": "/", "left": {"measure": 0}, "right": {"measure": 1}}
HALF_OF = {"op": "*", "left": {"number": 0.5}, "right": {"measure": 1}}
LESS_HALF = {"op": "-", "left": {"measure": 0}, "right": HALF_OF}
HALF = of_hut(">=", 0.5, PAID, LARGE, formula=SHARE)
NOT_LESS = of_hut(">=", 0, PAID, LARGE, formula=LESS_HALF)
NEVER_LESS = of_hut("<", 0, PAID, LARGE, formula=LESS_HALF, present=False)
TWO = of_hut(">=", 2, LARGE)
PAID_ONES = {"filters": [IS_PAID]}


@pytest.mark.parametrize(
    ("one", "other", "same"),
    [
        ([TWO, HALF], [TWO, NOT_LESS], True),
        ([HALF, TWO], [TWO, NEVER_LESS], True),
        # Of a hut that has none so large, none of the paid is no less than half of them.
        ([HALF], [NOT_LESS], False),
        # Of a hut of no stay at all nothing is less.
        ([NOT_LESS], [NEVER_LESS], False),
        ([TWO, HALF], [TWO, of_hut(">", 0, PAID, LARGE, formula=LESS_HALF)], False),
        ([TWO, HALF], [of_hut(">=", 3, LARGE), NOT_LESS], False),
        ([TWO, HALF], [TWO, of_hut(">=", 0, LARGE, PAID, formula=LESS_HALF)], False),
        # Which stays count is said of all of them, or of each number.
        ([of_hut(">=", 2, **PAID_ONES)], [of_hut(">=", 2, PAID)], True),
        ([of_hut("<", 2, **PAID_ONES)], [of_hut("<", 2, PAID)], False),
        ([TWO, of_hut(">=", 2, **PAID_ONES)], [of_hut(">=", 2, PAID), TWO], True),
    ],
)
def test_two_ways_of_writing_what_a_thing_comes_to_are_one_where_they_keep_the_same(
    one, other, same
):
    a, b = (held("d", "half", kind="condition", condition={"all_of": x}) for x in (one, other))
    assert dc.alike(KNOWN, a, b) is dc.alike(KNOWN, b, a) is same
    counts = [answered(asked(HUTS, *x)) for x in (one, other)]
    assert counts[0] == counts[1] or not same
    apart = [classes("d", "told", ("half", {"all_of": x}), ("few", fewer(1))) for x in (one, other)]
    assert dc.alike(KNOWN, *apart) is same


def test_the_writer_is_told_whose_rows_tell_it():
    assert reference(LIVELY) == {
        "definition": LIVELY.id,
        "reads": "condition",
        "table": HUTS,
        "told_by_rows_of": [STAYS],
        "within": ["question", "ever"],
    }
    monthly = reference(MONTHLY)
    assert monthly["told_by_rows_of"] == [STAYS] and monthly["anew"] == "month"
    assert "within" not in monthly
    assert "anew" not in reference(FILLED) and "within" not in reference(FILLED)


def test_which_days_are_said_only_beside_a_definition_that_leaves_them_open():
    with pytest.raises(ValidationError, match="within is said beside a definition"):
        Dimension(table=HUTS, column="side", label="side", within="ever")
    alone = held("a", "in the south", kind="condition", condition=IN_THE_SOUTH, since=SINCE)
    assert alone.since is not None
    with pytest.raises(ValidationError, match="the kind it holds"):  # whose day it is, none says
        held("a", "lively", kind="condition", condition=EITHER, since=SINCE)
