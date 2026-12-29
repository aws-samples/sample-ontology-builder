"""A definition read once more with what answers what it left open (core/query/
document_calculation.py `read`'s `answers`), and whether what is made of a definition that
answers is just what that one is held as (`takes_as_held`)."""

import json
from typing import Any

import pytest
from test_query_semantics import column, snapshot, table

from core.documents.definition_rules import Rule
from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation
from core.query import document_calculation as dc

RUNS = "dw.runs"
KNOWN = snapshot(
    [
        table(
            RUNS,
            [
                column("belt_id", "string", "identifier"),
                column("state", "string", "code"),
                column("gone", "double", "measure"),
                column("first", "double", "measure"),
                column("ran_on", "date", "time"),
            ],
        ),
        table(
            "dw.belts",
            [column("belt_id", "string", "identifier"), column("size", "double", "measure")],
        ),
    ]
)


def definition(word: str, says: str) -> DocumentDefinition:
    return DocumentDefinition(
        document_id="guide",
        document_name="Guide.pdf",
        word=word,
        meaning=says,
        kind="metric",
        citations=[],
        quotes=[says],
    )


class Asked(Exception):
    """What the first call was given."""


def given_to_a_reading(d: DocumentDefinition, others: list, rules: list, **more: Any) -> Any:
    class Client:
        def converse(self, **request: Any) -> Any:
            raise Asked(request["messages"][0]["content"][0]["text"])

    with pytest.raises(Asked) as asked:
        dc.read(Client(), "synthetic", KNOWN, d, others, "catalog", rules, **more)
    return json.loads(str(asked.value))


# A class said by its limits alone, the definition that says of what, and a sentence that does.
WORDS = {
    "en": ("Worn belt", "From 40 to 60 percent.", "Gone share", "What is gone of its thickness.",
           "The table is of the share.", "Of which share?"),
    "ko": ("마모 벨트", "40에서 60퍼센트까지.", "마모율", "두께에서 없어진 몫.",
           "표는 그 몫을 적은 것이다.", "어느 몫입니까?"),
    "ja": ("摩耗ベルト", "40から60パーセントまで。", "摩耗割合", "厚さのうち無くなった分。",
           "表はその割合である。", "どの割合ですか。"),
}  # fmt: skip


@pytest.mark.parametrize("lang", WORDS)
def test_what_answers_a_question_is_given_with_it(lang):
    word, says, other, means, told, asks = WORDS[lang]
    d, o, rule = definition(word, says), definition(other, means), Rule(told)
    before = given_to_a_reading(d, [o], [rule])
    assert before["others"] == [] and "answers" not in before["rules"][0]
    # The definition that answers is given though no word of the one read names it.
    after = given_to_a_reading(d, [o], [rule], answers={other: asks, told: asks})
    assert after["others"] == [{"word": other, "definition": means, "answers": asks}]
    assert after["rules"] == [{"n": 1, "says": told, "answers": asks}]
    assert {**after, "others": [], "rules": before["rules"]} == before
    # Of the others alone: one that is none of what is said to answer is not.
    assert given_to_a_reading(d, [o], [rule], answers={told: asks})["others"] == []


# ---- as that one is held --------------------------------------------------------------


def held(kind: str, table: str = RUNS, **structure: Any) -> ReadCalculation:
    of = {"id": dc.document_id("guide", "x"), "term": "x", "words": "-", "whole": True}
    return ReadCalculation(held={**of, "kind": kind, "table": table, **structure})


def rows(*state: str, column: str = "state", op: str = "in") -> dict[str, Any]:
    return {"table": RUNS, "column": column, "op": op, "value": [*state]}


def count(*filters: dict[str, Any], label: str = "n") -> dict[str, Any]:
    return {"table": RUNS, "aggregation": "count", "label": label, "filters": [*filters]}


def rate(of: dict[str, Any], every: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        count(of, label="a"),
        count(every, label="b"),
        {"label": "rate", "derive": {"op": "ratio", "of": 0, "other": 1}},
    ]


OUT, KEPT = rows("R"), rows("K", "M", op="not in")
RATE = held("measures", measures=rate(OUT, KEPT))
OVER = {"op": "/", "left": {"measure": 0}, "right": {"measure": 1}}


def busy(of: dict[str, Any], every: dict[str, Any], *beside: dict[str, Any]) -> ReadCalculation:
    """The belts whose own rate is over a limit."""
    figures = [{"aggregation": "count", "filters": [x]} for x in (of, every)]
    made = {"aggregation": "made", "op": ">=", "value": 0.8, "figures": figures, "formula": OVER}
    kept = [{"table": RUNS, "subject": "dw.belts", "filters": [*beside], "having": made}]
    return held("condition", "dw.belts", rows_in=kept)


def usual(of: dict[str, Any], every: dict[str, Any]) -> ReadCalculation:
    """The average of the belts' own rates."""
    by_belt = [{"table": RUNS, "column": "belt_id", "label": "belt"}]
    average = {"table": "over", "aggregation": "avg", "column": "rate", "label": "x"}
    of_each = {"measures": rate(of, every), "dimensions": by_belt}
    return held("measures", "over", over=of_each, measures=[average])


SHARE = {
    "op": "/",
    "left": {"column": {"table": RUNS, "column": "gone"}},
    "right": {"column": {"table": RUNS, "column": "first"}},
}
IN_HUNDREDS = {"op": "*", "left": {"number": 100}, "right": SHARE}


def over(e: dict[str, Any], value: float = 0.4) -> dict[str, Any]:
    return {"compared": {"expression": e, "op": ">=", "value": value}}


def all_of(*of: dict[str, Any]) -> dict[str, Any]:
    return {"all_of": [*of]}


def but(*of: dict[str, Any]) -> dict[str, Any]:
    return {"none_of": [*of]}


def any_of(*of: dict[str, Any]) -> dict[str, Any]:
    return {"any_of": [*of]}


def up_to(value: float) -> dict[str, Any]:
    return {"compared": {"expression": SHARE, "op": "<", "value": value}}


OUT_ROWS, OVER_ROWS = held("condition", condition=OUT), held("condition", condition=over(SHARE))
OUT_OR_NOT = held("condition", condition=rows("R", "M"))
WORN = held("condition", condition=all_of(over(SHARE), rows("R")))
GRADES = held(
    "classes",
    labels={
        "branches": [{"label": "good", "when": rows("R")}, {"label": "bad", "when": rows("M")}],
        "otherwise": "none",
    },
)


def total(column: str, *filters: dict[str, Any], label: str) -> dict[str, Any]:
    of = {"table": RUNS, "aggregation": "sum", "column": column, "label": label}
    return of | {"filters": [*filters]}


def times(by: float, of: int) -> dict[str, Any]:
    return {"op": "*", "left": {"number": by}, "right": {"measure": of}}


def left(*of_all: dict[str, Any], by: float = 0.6, kinds: tuple = ("S",)) -> ReadCalculation:
    """How thick belts were at first, less a part of what is gone of some."""
    figures = [
        total("first", rows("R"), *of_all, label="first"),
        total("gone", rows(*kinds), *of_all, label="gone"),
    ]
    less = {"op": "-", "left": {"measure": 0}, "right": times(by, 1)}
    made = {"op": "formula", "of": 0, "formula": less}
    return held("measures", measures=[*figures, {"label": "left", "derive": made}])


def counted(*filters: dict[str, Any]) -> ReadCalculation:
    return held("measures", measures=[count(*filters)])


def part(*filters: dict[str, Any]) -> ReadCalculation:
    made = {"op": "formula", "of": 0, "formula": times(0.6, 0)}
    figures = [total("gone", *filters, label="gone"), {"label": "part", "derive": made}]
    return held("measures", measures=figures)


NOT_TRIAL, DONE = rows("T", "D", column="belt_id", op="not in"), rows("done", column="belt_id")
IN_MAY = rows("2031-05-05", column="ran_on")
FROM_MAY = {"table": RUNS, "column": "ran_on", "op": ">=", "value": "2031-05-01"}


@pytest.mark.parametrize(
    ("read", "of", "as_held"),
    [
        # A part of its formula, of all of its rows or of those each of its numbers is of.
        (left(), part(rows("S")), True),
        (left(by=0.7), part(rows("S")), False),
        (left(DONE), part(rows("S"), NOT_TRIAL), True),
        (left(DONE), part(rows("S"), IN_MAY), False),
        (left(DONE, kinds=("S", "W")), part(rows("S"), NOT_TRIAL), False),
        # Rows that one of its numbers alone leaves out are not its own.
        (left(DONE), part(rows("S", "W"), NOT_TRIAL), False),
        # Of one number alone, what it is said to be of besides is its own; what is said of the
        # same column is how the other is counted.
        (counted(OUT, IN_MAY), counted(OUT), True),
        (counted(rows("K", "M", op="not in")), counted(rows("K", op="not in")), False),
        # The rate of each belt, over the same rows, or over others.
        (busy(OUT, KEPT), RATE, True),
        (busy(OUT, rows("K", op="not in")), RATE, False),
        (busy(rows("R", "D"), KEPT), RATE, False),
        # Of fewer of the belt's rows than it is: another rate.
        (busy(OUT, KEPT, rows("2031-05-05", column="ran_on", op="in")), RATE, False),
        # The average of each belt's own.
        (usual(OUT, KEPT), RATE, True),
        (usual(OUT, rows("K", op="not in")), RATE, False),
        # Beside other figures, or as what a number is made of.
        (held("measures", measures=[*rate(OUT, KEPT), count(OUT, label="c")]), RATE, True),
        (held("measures", measures=[count(OUT)]), RATE, False),
        # The rows it keeps, whatever else keeps fewer of them.
        (WORN, held("condition", condition=rows("R")), True),
        (WORN, held("condition", condition=rows("R", "D")), False),
        (WORN, held("condition", condition=over(SHARE)), True),
        (
            held("measures", measures=[count(OUT, over(SHARE))]),
            held("condition", condition=OUT),
            True,
        ),
        (held("measures", measures=[count(over(SHARE))]), held("condition", condition=OUT), False),
        # The number of a row, computed as it is or in another unit.
        (WORN, held("figure", figure=SHARE), True),
        (WORN, held("figure", figure=IN_HUNDREDS), False),
        (held("figure", figure=IN_HUNDREDS), held("figure", figure=SHARE), True),
        # One class of several.
        (held("condition", condition=rows("M")), GRADES, True),
        (held("condition", condition=rows("K")), GRADES, False),
        # Every row but those it keeps, as a condition of its own or of what a number counts.
        (held("condition", condition=but(OUT)), held("condition", condition=OUT), True),
        (held("condition", condition=all_of(DONE, but(OUT))), OUT_ROWS, True),
        (held("condition", condition=rows("R", op="not in")), OUT_ROWS, True),
        (counted(IN_MAY, but(OUT)), OUT_ROWS, True),
        # Those among others of the same column, by its values, or said each by itself.
        (held("condition", condition=rows("R", "M", op="not in")), OUT_ROWS, True),
        (held("condition", condition=but(OUT, rows("M"))), OUT_ROWS, True),
        (held("condition", condition=all_of(but(rows("M")), but(OUT))), OUT_ROWS, True),
        (counted(IN_MAY, rows("R", "M", op="not in")), OUT_ROWS, True),
        (held("condition", condition=rows("R", "M")), OUT_ROWS, True),
        (held("condition", condition=any_of(OUT, rows("M"))), OUT_ROWS, True),
        (held("condition", condition=any_of(OUT, IN_MAY)), OUT_ROWS, True),
        (held("condition", condition=rows("R", "K", "M", op="not in")), OUT_OR_NOT, True),
        (held("condition", condition=but(rows("K"), OUT, rows("M"))), OUT_OR_NOT, True),
        (held("condition", condition=rows("R", "K", op="not in")), OUT_OR_NOT, False),
        (held("condition", condition=rows("R", "K")), OUT_OR_NOT, False),
        # Not where it says nothing of them, nor where it leaves out a part of them.
        (held("condition", condition=rows("M")), OUT_ROWS, False),
        (held("condition", condition=rows("K", "M", op="not in")), OUT_ROWS, False),
        (held("condition", condition=up_to(0.3)), OVER_ROWS, False),
        (held("condition", condition=up_to(0.6)), OVER_ROWS, False),
        (held("condition", condition=all_of(up_to(0.4), over(SHARE, 0.1))), OVER_ROWS, True),
        (held("condition", condition=all_of(up_to(0.8), over(SHARE, 0.1))), OVER_ROWS, False),
        # In a part of a condition: belts out are not counted before May.
        (counted(any_of(rows("R", op="not in"), FROM_MAY)), OUT_ROWS, True),
        (counted(but(all_of(OUT, but(FROM_MAY)))), OUT_ROWS, True),
        (counted(but(all_of(rows("R", "D"), but(FROM_MAY)))), OUT_ROWS, True),
        (counted(any_of(all_of(OUT, IN_MAY), all_of(rows("M"), DONE))), OUT_ROWS, True),
        (counted(any_of(rows("M", op="not in"), FROM_MAY)), OUT_ROWS, False),
        (counted(but(all_of(rows("K"), but(FROM_MAY)))), OUT_ROWS, False),
        (counted(any_of(all_of(over(SHARE), IN_MAY), rows("R"))), WORN, False),
        # In a class of its own, and in what the rows of each thing are or come to.
        (GRADES, OUT_ROWS, True),
        (GRADES, held("condition", condition=rows("D")), False),
        (busy(rows("D"), KEPT, OUT), OUT_ROWS, True),
        (
            busy(OUT, any_of(rows("M", op="not in"), FROM_MAY)),
            held("condition", condition=rows("M")),
            True,
        ),
        (busy(OUT, KEPT), OUT_ROWS, True),
        (busy(OUT, KEPT), held("condition", condition=rows("D")), False),
        # The rest of the rows both are of: the belts out of use that are not worn.
        (held("condition", condition=all_of(but(over(SHARE)), rows("R"))), WORN, True),
        (held("condition", condition=all_of(rows("R"), but(over(SHARE)), DONE)), WORN, True),
        (held("condition", condition=but(all_of(over(SHARE), rows("R")))), WORN, True),
        (held("condition", condition=but(over(SHARE))), WORN, False),
        (held("condition", condition=but(over(SHARE), rows("R"))), WORN, False),
        (held("condition", condition=all_of(but(over(SHARE)), rows("M"))), WORN, False),
        (held("condition", condition=all_of(but(over(IN_HUNDREDS)), rows("R"))), WORN, False),
        # What it says by leaving out is what the rest of it is said by.
        (held("condition", condition=OUT), held("condition", condition=but(OUT)), True),
        # Every class but one, that one and others, and the class of all the rest.
        (held("condition", condition=rows("R", op="not in")), GRADES, True),
        (held("condition", condition=rows("R", "K", op="not in")), GRADES, True),
        (held("condition", condition=rows("R", "M", op="not in")), GRADES, True),
        (held("condition", condition=rows("K", op="not in")), GRADES, False),
        # What the rows of each thing come to is taken whole.
        (busy(OUT, KEPT), busy(OUT, KEPT), True),
        (busy(OUT, KEPT), busy(OUT, rows("K", op="not in")), False),
        (RATE, busy(OUT, KEPT), False),
    ],
)
def test_what_is_made_of_a_definition_is_just_what_it_is_held_as(read, of, as_held):
    assert dc.takes_as_held(KNOWN, read, of) is as_held


def test_what_is_not_of_the_form_of_now_is_taken_for_nothing():
    assert not dc.takes_as_held(KNOWN, RATE, ReadCalculation(held={"kind": "measures"}))
