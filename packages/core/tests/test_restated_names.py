"""The words of a calculation's name in a question (core/query/restated_rows.py, 1). A term the
question says there alone is the definition's own only where its calculation counts by it: what
the calculation does not hold still narrows it, or is asked where it may be what the document
says by another column. Taken off the whole question, it is not lost of the figures beside."""

import pytest
from test_restated_rows import (
    ALONE,
    CONSTANT,
    DONE,
    DONE_RATE,
    L1,
    OIL,
    PER_DONE,
    PER_REWORK,
    RATE,
    REPAIR_COLUMNS,
    REWORK,
    TYRE,
    UNSETTLED,
    answered,
    codes,
    concept,
    cond,
    count,
    definition,
    figure,
    hours,
    noted,
    per_repair,
    ref,
    spec,
    told,
    urgent,
    world,
)

from core.query.spec_attempt import read_held

NAME, BESIDE = "held.name_unsettled", "held.beside_unsettled"
AVERAGE = hours("평균 시간") | {"aggregation": "avg"}
WORKS = definition("a1", "재작업 건수", count("재작업 건수", REWORK))
TYRES = definition("a2", "타이어비중", count("t", TYRE), count("n"))  # 4/8
LINES = [{"table": "plant.machines", "column": "line", "label": "line"}]
SAID = {"used_terms": ["재작업"]}
LONG = cond("hours", ">=", "2")  # 7 repairs, 1 of them a rework
WIDER = cond("rework", "in", ["Y", "R"])  # what the document counts, and what it does not


def of_term(*conditions, name="재작업", **more):
    return [concept(name, *conditions, **more)]


# What the calculation holds already.


@pytest.mark.parametrize(
    "question", ["재작업 건수와 평균 시간은?", "재작업 건수와 재작업 건의 평균 시간은?"]
)
def test_a_term_all_it_counts_is_of_stays_with_every_figure(question):
    """2 reworks, 1.5 hours on average and 1 of tyres among them; not 4.0 and 4 of 8."""
    view = world(WORKS, TYRES)
    asked = spec(ref(WORKS), AVERAGE, ref(TYRES, "y"), **SAID)
    [row] = told(view, asked, question)
    assert row[:3] == (2, 1.5, 0.5)
    assert "held.restated" not in [code for code, _ in noted(view, asked, question)]
    by_line = spec(ref(WORKS), AVERAGE, dimensions=LINES, **SAID)
    assert [r[:3] for r in told(view, by_line, question)] == [("L1", 2, 1.5)]
    assert figure(view, spec(ref(WORKS, **SAID)), question) == 2


def test_a_term_wider_than_the_figure_it_counts_is_its_own():
    """The document counts one of the two kinds the person's term names: of all, and of the
    done, whichever of the name's two terms is said first."""
    view = world(RATE, DONE_RATE, terms=[*of_term(WIDER), concept("완료", DONE)])
    for asked in (spec(ref(RATE), **SAID), spec(ref(RATE, **SAID))):
        assert figure(view, asked, ALONE) == 0.25
    for said in (["완료", "재작업"], ["재작업", "완료"]):
        for asked in (
            spec(ref(DONE_RATE), used_terms=said),
            spec(ref(DONE_RATE, used_terms=said)),
        ):
            assert figure(view, asked, "완료재작업률은?") == 1 / 3


def test_nor_does_it_narrow_the_rate_where_a_figure_beside_takes_no_condition():
    """Of the hours per repair it is not known, and left to both it would be 2 of the 2."""
    rework = REPAIR_COLUMNS[2].model_copy(update={"values": ["Y", "N", "R"]})
    view = per_repair()
    repairs = view.table("plant.repairs")
    known = [rework if c.name == "rework" else c for c in repairs.columns]
    tables = [
        t.model_copy(update={"columns": known}) if t.id == repairs.id else t for t in view.tables
    ]
    view = world(RATE, terms=of_term(WIDER), view=view.model_copy(update={"tables": tables}))
    per = {"metric": "plant.repairs.per", "label": "건당 시간"}
    assert told(view, spec(per, ref(RATE), **SAID), "건당 시간과 재작업률은?") == UNSETTLED
    # Of two such terms, both are told.
    of_both = definition("b2", "완료재작업비율", count("r", REWORK, DONE), count("n"))
    terms = [*of_term(WIDER), concept("완료", cond("status", "in", ["done", "open"]))]
    view = world(of_both, terms=terms, view=view)
    asked = spec(per, ref(of_both), used_terms=["재작업", "완료"])
    question = "건당 시간과 완료재작업비율은?"
    refused = read_held(view, asked, question, may_send_back=False).refused
    assert refused == (UNSETTLED, {"term": "완료재작업비율", "conditions": "재작업, 완료"})


# What it does not hold.


def test_a_term_that_says_more_than_the_calculation_narrows_it():
    """The person's rework is of oil too: 1, not the document's 2. Said beside it or of the
    whole question, by line, and with another figure."""
    view = world(WORKS, terms=of_term(REWORK, OIL))
    question = "재작업 건수는?"
    assert figure(view, spec(ref(WORKS), **SAID), question) == 1
    assert figure(view, spec(ref(WORKS, **SAID)), question) == 1
    assert told(view, spec(ref(WORKS), dimensions=LINES, **SAID), question) == [("L1", 1)]
    [row] = told(view, spec(ref(WORKS), AVERAGE, **SAID), "재작업 건수와 평균 시간은?")
    assert row[:2] == (1, 1.0)


def test_figures_of_the_same_rows_are_all_of_the_term():
    """The hours per repair, a repair one that is done: 17 over 6, not 32 over 8."""
    per = definition("a3", "수리 건당 시간", hours("h"), count("n"))
    view = world(per, terms=of_term(DONE, name="수리"))
    for asked in (spec(ref(per), used_terms=["수리"]), spec(ref(per, used_terms=["수리"]))):
        assert figure(view, asked, "수리 건당 시간은?") == 17 / 6


@pytest.mark.parametrize(
    ("over", "under", "answer"),
    [
        # Every figure is called a repair: of those done, 2 of 6 are reworks.
        ("재작업한 수리", "전체 수리", 1 / 3),
        # One is, or none: the document may call a repair what it counts by another column.
        ("재작업", "전체 수리", NAME),
        ("수리 중 재작업", "전체", NAME),
        ("a", "b", NAME),
    ],
)
def test_figures_of_other_rows_are_of_the_term_where_each_is_called_so(over, under, answer):
    rate = definition("a4", "수리 재작업률", count(over, REWORK), count(under))
    view = world(rate, terms=of_term(DONE, name="수리"))
    question, said = "수리 재작업률은?", {"used_terms": ["수리"]}
    assert figure(view, spec(ref(rate), **said), question) == answer
    assert figure(view, spec(ref(rate, **said)), question) == answer
    if answer != NAME:
        [row] = told(view, spec(count("n"), ref(rate), **said), "그 건수와 수리 재작업률은?")
        assert row[:2] == (6, pytest.approx(answer, abs=5e-4))
        assert noted(view, spec(ref(rate), **said), question) == []
    # Said outside of the name too, it is a condition as any.
    assert figure(view, spec(ref(rate), **said), "수리 중 수리 재작업률은?") == 1 / 3


@pytest.mark.parametrize("own", [(LONG,), (REWORK, OIL), (cond("rework", "=", "N"),)])
def test_a_term_the_calculation_holds_a_part_of_or_none_is_asked(own):
    """The rework rate of the document, and a rework of the person's that is not it."""
    view = world(RATE, terms=of_term(*own))
    for asked in (spec(ref(RATE), **SAID), spec(ref(RATE, **SAID))):
        assert told(view, asked, ALONE) == NAME


def test_a_term_whose_condition_is_written_too_is_not_asked_of():
    """Of the repairs of 2 hours or more 1 of 7 is a rework, wherever the term and its condition
    are said, and of those of 2 or 3 one of 3; by another condition it is still to be asked."""
    view, long = world(RATE, terms=of_term(LONG)), {"filters": [LONG]}
    for asked in (
        spec(ref(RATE), **SAID, **long),
        spec(ref(RATE, **SAID), **long),
        spec(ref(RATE, **long), **SAID),
        spec(ref(RATE, **SAID, **long)),
    ):
        assert figure(view, asked, ALONE) == 1 / 7
    upto = {"filters": [cond("hours", "between", ["2", "3"])]}
    assert figure(view, spec(ref(RATE), **SAID, **upto), ALONE) == 1 / 3
    for other in (cond("hours", ">=", "1"), L1):
        assert told(view, spec(ref(RATE), **SAID, filters=[other]), ALONE) == NAME


def test_asked_which_the_writer_leaves_the_term_out_or_writes_its_condition():
    view = world(RATE, terms=of_term(LONG))
    first = spec(ref(RATE, "재작업률"), **SAID)
    found, readings = answered(view, ALONE, first, spec(ref(RATE, "재작업률")))
    assert (found.rows, readings) == ([["0.25", "2", "8"]], 2)
    assert "defined.unlisted" in codes(found)  # the term's condition is not in the answer
    for kept, said in (({}, "defined.unlisted"), (SAID, "defined.conditions")):
        again = spec(ref(RATE, "재작업률"), filters=[LONG], **kept)
        found, readings = answered(view, ALONE, first, again)
        assert (found.rows, readings) == ([["0.142857", "1", "7"]], 2)
        assert said in codes(found)  # left in, the term is said to be what was counted
    found, readings = answered(view, ALONE, first)
    assert (found.status, found.refusal.code, readings) == ("not_answerable", NAME, 2)
    assert found.refusal.params == {"term": "재작업률", "said": "재작업"}


def test_a_term_the_calculation_does_not_hold_is_said_to_be_left_out():
    """Left out of the spec: a word of the name the calculation counts by needs no word,
    counted by it as it is written or by the id of a condition held."""
    by_id = definition("a8", "재작업률", count("r", {"definition": "d1"}), count("n"))
    view = world(by_id, terms=[*of_term(REWORK), urgent(REWORK)])
    found, _ = answered(view, ALONE, spec(ref(by_id, "재작업률")))
    assert (found.rows, "defined.unlisted" in codes(found)) == ([["0.25", "2", "8"]], False)
    for own, unlisted in ((REWORK, False), (LONG, True)):
        found, _ = answered(world(RATE, terms=of_term(own)), ALONE, spec(ref(RATE, "재작업률")))
        assert (found.rows, "defined.unlisted" in codes(found)) == (
            [["0.25", "2", "8"]],
            unlisted,
        )


def test_a_word_of_the_name_said_beside_it_is_the_terms():
    """ "재작업" is "재작업 수" too, by its short form: beside the name it is the term, and calls
    the definition where nothing else does."""
    works = definition("b1", "재작업 수", count("n", REWORK))
    view = world(works, RATE)
    asked = spec(ref(works, "재작업 수"), AVERAGE)
    found, _ = answered(view, "재작업 수와 재작업의 평균 시간은?", asked)
    assert (found.rows, "defined.unlisted" in codes(found)) == ([["2", "4.0"]], True)
    for question in ("재작업 수는?", "재작업은 몇 건?"):
        found, _ = answered(view, question, spec(ref(works, "재작업 수")))
        assert (found.rows, codes(found)) == ([["2"]], [])
    # And a figure whose label says it is of the term, the short form of a name or not.
    asked = spec(ref(works), ref(RATE, "y"), AVERAGE | {"label": "재작업 평균 시간"}, **SAID)
    [row] = told(view, asked, "재작업 수와 재작업률, 그 평균 시간은?")
    assert row[:3] == (2, 0.25, 1.5)
    asked = spec(ref(works), ref(RATE, "y"), AVERAGE | {"label": "재작업 수의 평균 시간"}, **SAID)
    assert told(view, asked, "재작업 수와 재작업률, 그 평균 시간은?") == BESIDE


# The figures beside one whose own the term is.


@pytest.mark.parametrize(
    ("label", "answer"),
    [
        ("재작업 건수", (0.25, 2)),
        ("재작업한 건", (0.25, 2)),
        ("전체 수리 건수", BESIDE),
        ("건수", BESIDE),
        ("재작업률의 분모", BESIDE),  # the definition's name is no word of its own
    ],
)
def test_a_figure_beside_is_of_the_term_where_its_label_says_so(label, answer):
    found = told(world(RATE), spec(ref(RATE), count(label), **SAID), "재작업률과 그 건수는?")
    assert found == answer if isinstance(answer, str) else found[0][:2] == answer


def test_said_outside_of_the_name_it_is_of_every_figure():
    asked = spec(ref(RATE), count("건수"), AVERAGE, **SAID)
    [row] = told(world(RATE), asked, "재작업 건수와 재작업률, 평균 시간은?")
    assert row[:3] == (0.25, 2, 1.5)


def test_one_figure_of_several_not_known_is_enough_to_ask():
    asked = spec(ref(RATE), count("재작업 건수"), AVERAGE, **SAID)
    found, readings = answered(world(RATE), "재작업률과 그 건수, 평균 시간은?", asked)
    assert (found.refusal.code, readings) == (BESIDE, 2)
    assert found.refusal.params == {"term": "재작업률", "said": "재작업", "measures": "'평균 시간'"}


def test_all_that_is_asked_of_two_terms_is_told_at_once():
    def asked_of(view, asked, question):
        sent = read_held(view, asked, question, may_send_back=True).correction
        return [line for line in sent.splitlines() if line.startswith("- ")]

    share = definition("a9", "완료비중", count("d", DONE), count("n"))
    asked = spec(ref(RATE), ref(share, "y"), count("건수"), used_terms=["재작업", "완료"])
    assert asked_of(world(RATE, share), asked, "재작업률과 완료비중, 그 건수는?") == [
        "- '재작업': 정의 '재작업률'(measures[0]), 옆 수치 'y', '건수'",
        "- '완료': 정의 '완료비중'(measures[1]), 옆 수치 'x', '건수'",
    ]
    view = world(DONE_RATE, terms=[*of_term(LONG), concept("완료", OIL)])
    both = spec(ref(DONE_RATE), used_terms=["완료", "재작업"])
    refers = f'{{"definition": "{DONE_RATE.id}"}} (\'완료재작업률\')'
    assert asked_of(view, both, "완료재작업률은?") == [
        f"- measures[0]: {refers}와 완료",
        f"- measures[0]: {refers}와 재작업",
    ]


def test_a_figure_that_says_the_rows_itself_is_not_asked_of():
    for own in ({"filters": [REWORK]}, {"filters": [REWORK, L1]}, SAID):
        asked = spec(ref(RATE), count("건수") | own, **SAID)
        [row] = told(world(RATE), asked, "재작업률과 그 건수는?")
        assert row[:2] == (0.25, 2)


def test_figures_beside_are_not_asked_of_where_the_whole_question_writes_the_condition():
    """The reworks written out of the whole question are of the repairs beside too: 2, as with
    no term said; of oil alone, it is not known."""
    view, question = world(RATE), "재작업률과 수리 건수는?"
    asked = spec(ref(RATE), count("n"), filters=[REWORK])
    for more in ({}, SAID):
        [row] = told(view, asked.model_copy(update={"used_terms": [], **more}), question)
        assert row[:2] == (0.25, 2)
    assert told(view, spec(ref(RATE), count("n"), filters=[OIL], **SAID), question) == BESIDE
    asked = spec(ref(RATE), ref(TYRES, "y"), filters=[REWORK], **SAID)
    [row] = told(world(RATE, TYRES), asked, "재작업률과 타이어비중은?")
    assert row[:2] == (0.25, 0.5)


def test_another_definition_beside_is_a_figure_beside():
    """4 of 8 are of tyres, 1 of the 2 reworks; 32 hours of 8 repairs, 3 of the 2 reworks."""
    view = world(RATE, TYRES, PER_DONE)
    question = "재작업률과 타이어비중은?"
    assert told(view, spec(ref(RATE), ref(TYRES, "타이어비중"), **SAID), question) == BESIDE
    [row] = told(view, spec(ref(RATE), ref(TYRES, "재작업 중 타이어비중"), **SAID), question)
    assert row[:2] == (0.25, 0.5)
    # Its own name says the term, and its calculation does not hold it.
    per = definition("a5", "재작업 건당 시간", hours("h"), count("n"))
    [row] = told(
        world(RATE, per), spec(ref(RATE), ref(per, "y"), **SAID), "재작업률과 재작업 건당 시간은?"
    )
    assert row[:2] == (0.25, 1.5)
    # Both hold it: each is as the document counts it.
    [row] = told(
        world(RATE, PER_REWORK),
        spec(ref(RATE), ref(PER_REWORK, "y"), **SAID),
        "재작업률과 재작업 1건당 수리 건수는?",
    )
    assert row[:2] == (0.25, 4.0)
    # One the question does not name counts some of its rows by it too.
    other = definition("a6", "불량률", count("f", REWORK), count("n"))
    both = world(RATE, other)
    assert (
        told(both, spec(ref(RATE), ref(other, "불량률"), **SAID), "재작업률과 불량률은?") == BESIDE
    )
    # Called by it, it is said of what that one counts by already: 2 of 8, not of 2.
    asked = spec(ref(RATE), ref(other, "재작업 불량률"), **SAID)
    [row] = told(both, asked, "재작업률과 불량률은?")
    assert row[:2] == (0.25, 0.25)


@pytest.mark.parametrize(
    ("again", "answer"),
    [
        (spec(ref(RATE), count("건수", **SAID)), (0.25, 2)),
        (spec(ref(RATE), count("건수")), (0.25, 8)),
        (spec(ref(RATE), count("건수", REWORK)), (0.25, 2)),
        (spec(ref(RATE), count("재작업 건수"), **SAID), (0.25, 2)),
    ],
)
def test_asked_of_which_the_writer_says_it_of_each(again, answer):
    question = "재작업률과 건수는?"
    found, readings = answered(world(RATE), question, spec(ref(RATE), count("건수"), **SAID), again)
    assert readings == 2
    [row] = found.rows
    assert (float(row[0]), int(row[1])) == answer


def test_what_is_left_of_two_terms():
    """One goes where a label says it, the other stays: 1 of 2 repairs of tyres and rework."""
    asked = spec(ref(RATE), count("재작업 건수"), used_terms=["재작업", "타이어"])
    [row] = told(world(RATE), asked, "재작업률과 그 건수는?")
    assert row[:2] == (0.25, 1)
    # Of the one the calculation counts by, the other it does not hold.
    held = definition("a7", "타이어재작업률", count("r", REWORK), count("t"))
    asked = spec(ref(held), count("타이어 재작업 건수"), used_terms=["재작업", "타이어"])
    assert told(world(held), asked, "타이어재작업률과 그 건수는?") == NAME


def test_a_term_of_a_question_that_counts_over_its_groups():
    """The rework rate of each line (0.4 and 0), averaged."""
    over = {"measures": [ref(RATE, "r")], "dimensions": LINES}
    mean = {"aggregation": "avg", "table": "over", "column": "m0", "label": "평균"}
    question = "라인별 재작업률의 평균은?"
    assert figure(world(RATE), spec(mean, over=over, **SAID), question) == 0.2
    # A line of no rework is one of the lines, or none: not as a figure's own condition leaves it.
    counted = over | {"measures": [ref(RATE, "r"), count("재작업 건수")]}
    assert told(world(RATE), spec(mean, over=counted, **SAID), question) == CONSTANT
