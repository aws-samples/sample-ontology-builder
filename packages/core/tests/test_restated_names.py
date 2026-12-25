"""The words of a calculation's name in a question (core/query/restated_rows.py, 1). A term
that is one of them is the definition's own only where its calculation counts by it. Where it
does not, the term may be what the document says by another column, or the rows the person asks
about, and nothing the two are called tells which: the writer is told both readings and says
one, as it does of a term the question says nowhere else. Taken off the whole question, a term
is not lost of the figures beside, nor is what is said of these said of the definition."""

import pytest
from test_restated_numbers import n, of, single, where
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
    REWORKED,
    TYRE,
    UNSETTLED,
    answered,
    codes,
    concept,
    cond,
    count,
    counted,
    definition,
    figure,
    hours,
    kept,
    noted,
    on_machine,
    per_repair,
    ref,
    spec,
    told,
    urgent,
    world,
)

from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.model import Concept, TextForm
from core.query.document_held import document_id
from core.query.restated_rows import names_own
from core.query.spec_attempt import read_held

BESIDE = "held.beside_unsettled"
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


def test_a_term_all_it_counts_is_of_stays_with_every_figure():
    """2 reworks, 1.5 hours on average and 1 of tyres among them; not 4.0 and 4 of 8."""
    view, question = world(WORKS, TYRES), "재작업 건수와 재작업 건의 평균 시간, 타이어비중은?"
    asked = spec(ref(WORKS), AVERAGE, ref(TYRES, "y"), **SAID)
    [row] = told(view, asked, question)
    assert row[:3] == (2, 1.5, 0.5)
    assert "held.restated" not in [code for code, _ in noted(view, asked, question)]
    # Said in the one's name alone, whether the other definition is of those rows is not said.
    alone = "재작업 건수와 타이어비중은?"
    assert told(view, asked, alone) == UNSETTLED
    assert kept(view, asked, alone)[0][:3] == (2, 1.5, 0.5)
    for question in ("재작업 건수와 평균 시간은?", "재작업 건수와 재작업 건의 평균 시간은?"):
        by_line = spec(ref(WORKS), AVERAGE, dimensions=LINES, **SAID)
        assert [r[:3] for r in told(view, by_line, question)] == [("L1", 2, 1.5)]
        assert figure(view, spec(ref(WORKS, **SAID)), question) == 2


def test_a_term_wider_than_the_figure_it_counts_may_be_the_rows():
    """The document counts one of the two kinds the person's term names: of all, and of the
    done, whichever of the name's two terms is said first. Of the rows of both kinds it is a
    number of its own, here of no row of the other: the writer is told of that term alone."""
    view = world(RATE, DONE_RATE, terms=[*of_term(WIDER), concept("완료", DONE)])
    for asked in (spec(ref(RATE), **SAID), spec(ref(RATE, **SAID))):
        assert told(view, asked, ALONE) == UNSETTLED
        assert kept(view, asked, ALONE)[0][:3] == (1.0, 2, 2)
    for said in (["완료", "재작업"], ["재작업", "완료"]):
        for asked in (
            spec(ref(DONE_RATE), used_terms=said),
            spec(ref(DONE_RATE, used_terms=said)),
        ):
            sent = read_held(view, asked, "완료재작업률은?", may_send_back=True)
            assert "')와 재작업\n" in sent.correction
            assert kept(view, asked, "완료재작업률은?")[0][:3] == (1.0, 2, 2)
            assert figure(view, sent.rows_told.without, "완료재작업률은?") == 1 / 3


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


@pytest.mark.parametrize("question", ["재작업 건수는?", "재작업만 보면?", "그 값은?"])
def test_a_term_that_says_more_than_the_calculation_is_asked(question):
    """The person's rework is of oil too: 1, not the document's 2. Said beside it or of the
    whole question, by line, and with another figure."""
    view = world(WORKS, terms=of_term(REWORK, OIL))
    for asked in (spec(ref(WORKS), **SAID), spec(ref(WORKS, **SAID))):
        assert told(view, asked, question) == UNSETTLED
        assert kept(view, asked, question)[0][0] == 1
    assert kept(view, spec(ref(WORKS), dimensions=LINES, **SAID), question) == [("L1", 1)]
    [row] = kept(view, spec(ref(WORKS), AVERAGE, **SAID), question)
    assert row[:2] == (1, 1.0)
    assert figure(view, spec(ref(WORKS)), question) == 2


def of_concept(view, *names):
    """`view`, a row of the repairs an instance of a concept that goes by these names."""
    binding = {"table": "plant.repairs", "columns": ["repair_id"], "identity": True}
    label, *synonyms = names
    concept_ = Concept(name="thing", label=label, synonyms=synonyms, bindings=[binding])
    return view.model_copy(update={"concepts": [concept_]})


@pytest.mark.parametrize("a_row", ["기록", "수리"])
@pytest.mark.parametrize(
    ("over", "under"),
    [
        ("재작업한 수리", "전체 수리"),
        ("재작업", "수리 건수"),
        ("수리 건수", "전체 수리"),
        ("a", "b"),
    ],
)
def test_nothing_its_figures_or_its_rows_are_called_says_which_is_asked(a_row, over, under):
    """2 of the document's 8 repairs are reworks, 2 of the 6 the person calls so, those done.
    What the document calls a figure, and what a row is to the knowledge, were each once taken
    to say that the person's are asked."""
    rate = definition("a4", "수리 재작업률", count(over, REWORK), count(under))
    view = of_concept(world(rate, terms=of_term(DONE, name="수리", synonyms=["정비"])), a_row)
    said = {"used_terms": ["수리"]}
    for question in (
        "수리 재작업률은?",
        # Said outside of the name too, before it and after, and by no name of it.
        "수리 중 수리 재작업률은?",
        "수리 재작업률은? 수리가 늘었는지 보려고 해.",
        "수리만 보면?",
    ):
        for asked in (spec(ref(rate), **said), spec(ref(rate, **said))):
            assert told(view, asked, question) == UNSETTLED
            assert kept(view, asked, question)[0][0] == pytest.approx(1 / 3, abs=5e-4)
        assert figure(view, spec(ref(rate)), question) == 0.25
        [row] = kept(view, spec(count("n"), ref(rate), **said), question)
        assert row[:2] == (6, pytest.approx(1 / 3, abs=5e-4))


def test_a_name_the_question_says_by_another_word_of_its_concept_says_the_term():
    """The guide writes "수리", the person "정비", and they are one concept's names."""
    rate = definition("a4", "수리 재작업률", count("재작업", REWORK), count("전체"))
    repair = Concept(name="repair", label="수리", synonyms=["정비"])
    view = world(rate, terms=of_term(DONE, name="정비")).model_copy(update={"concepts": [repair]})
    for asked in (spec(ref(rate), used_terms=["정비"]), spec(ref(rate, used_terms=["정비"]))):
        assert told(view, asked, "정비 재작업률은?") == UNSETTLED


@pytest.mark.parametrize(
    ("said", "of_both"), [(["수리"], 0.5), (["재작업", "수리"], 1.5), (["수리", "재작업"], 1.5)]
)
def test_the_writer_is_told_of_each_term_of_the_name_and_may_keep_one(said, of_both):
    """The hours of rework for each repair: 3 over the document's 8, over the 6 done, or over
    the 2 of these reworked."""
    per = definition("a5", "수리당 재작업 시간", hours("재작업 시간", REWORK), count("수리 건수"))
    view = world(per, terms=[*of_term(DONE, name="수리"), REWORKED])
    question = "수리당 재작업 시간은?"
    for asked, one in (
        (spec(ref(per), used_terms=said), spec(ref(per), used_terms=["수리"])),
        (spec(ref(per, used_terms=said)), spec(ref(per, used_terms=["수리"]))),
    ):
        read = read_held(view, asked, question, may_send_back=True)
        assert f"')와 {', '.join(said)}\n" in read.correction
        assert kept(view, asked, question)[0][0] == of_both
        assert figure(view, read.rows_told.without, question) == 3 / 8
        again = read_held(view, one, question, may_send_back=False, rows_told=read.rows_told)
        assert counted(view, again, question)[0][0] == 0.5
    by_line = kept(view, spec(ref(per), dimensions=LINES, used_terms=["수리"]), question)
    assert [row[:2] for row in by_line] == [("L1", 0.75), ("L2", 0.0)]


def test_a_term_of_another_table_is_asked_of_too():
    """The hours for each machine repaired, 32 over 3, or those of site A alone: 25 over 2."""
    machines = count("장비 수") | {"aggregation": "count_distinct", "column": "machine_id"}
    per = definition("a5", "장비당 시간", hours("시간"), machines)
    view = world(per, terms=[concept("장비", on_machine("site", "=", "A"), on="plant.machines")])
    for asked in (spec(ref(per), used_terms=["장비"]), spec(ref(per, used_terms=["장비"]))):
        assert told(view, asked, "장비당 시간은?") == UNSETTLED
        assert kept(view, asked, "장비당 시간은?")[0][0] == 12.5
    assert figure(view, spec(ref(per)), "장비당 시간은?") == 32 / 3


def test_a_term_the_question_says_nowhere_is_asked_of():
    """Said by no word of the question, it may be the writer's reading of the name: 1 of the 2
    reworks is of a tyre, 4 of the 8 repairs."""
    view, asked = world(TYRES), spec(ref(TYRES, **SAID))
    assert told(view, asked, "타이어비중은?") == told(view, asked, "그 비중은?") == UNSETTLED
    assert kept(view, asked, "타이어비중은?")[0][0] == 0.5
    assert figure(view, asked, "재작업 중 타이어비중은?") == 0.5
    left = spec(ref(TYRES, excluded_terms=["재작업"]))
    assert told(view, left, "타이어비중은?") == UNSETTLED
    assert kept(view, left, "타이어비중은?")[0][0] == 0.5  # 3 of the other 6
    assert figure(view, left, "재작업 말고 타이어비중은?") == 0.5


def test_a_condition_every_figure_has_may_be_what_the_document_calls_so():
    """The document's repairs are those of oil, 2 of 4 of them of 5 hours or more, the person's
    those done, 1 of 6: 1 of 3, of both, is what is counted where the writer says so."""
    long = definition(
        "a6", "수리 장시간비율", count("긴 수리", OIL, cond("hours", ">=", "5")), count("수리", OIL)
    )
    view, said = world(long, terms=of_term(DONE, name="수리")), {"used_terms": ["수리"]}
    question = "수리 장시간비율은?"
    for asked in (spec(ref(long), **said), spec(ref(long, **said))):
        assert told(view, asked, question) == told(view, asked, "그 값은?") == UNSETTLED
        assert kept(view, asked, question)[0][0] == pytest.approx(1 / 3, abs=5e-4)
    assert figure(view, spec(ref(long), filters=[DONE], **said), question) == 1 / 3
    assert figure(view, spec(ref(long)), question) == 0.5


@pytest.mark.parametrize("most", [1, 100])
def test_of_a_rate_written_as_one_average_it_is_asked_as_of_two_counts(most):
    """The average of 1 where reworked, else 0: 2 of the 8, or 1 of the 7 of 2 hours or more."""
    rate = single(of("avg", where(REWORK, n(most), n(0))))
    view = world(rate, terms=of_term(LONG))
    for asked in (
        spec(ref(rate), **SAID),
        spec(ref(rate, **SAID)),
        spec(ref(rate, **SAID), count("전체 건수")),
    ):
        assert told(view, asked, "재작업률과 전체 건수는?") == UNSETTLED
        found = kept(view, asked, "재작업률과 전체 건수는?")[0][0]
        assert found == pytest.approx(most / 7, abs=5e-4)
    # Its condition written too, it is said.
    asked = spec(ref(rate), **SAID, filters=[LONG])
    assert figure(view, asked, ALONE) == pytest.approx(most / 7, abs=5e-4)
    found, readings = answered(view, ALONE, spec(ref(rate, "재작업률"), **SAID), spec(ref(rate)))
    assert ([float(x) for x in found.rows[0]], readings) == ([most / 4], 2)


@pytest.mark.parametrize(
    "name", ["재작업 건수", "월 재작업 인원", "타이어 재작업 건수", "재작업 지표"]
)
def test_one_figure_called_by_the_term_and_counted_by_another_column_is_asked(name):
    """The document's reworks are the 4 of tyres, the person's the 7 of 2 hours or more."""
    tyres, question = definition("a1", name, count("n", TYRE)), f"{name}는?"
    view, asked = world(tyres, terms=of_term(LONG)), spec(ref(tyres), **SAID)
    assert told(view, asked, question) == told(view, asked, "그 값은?") == UNSETTLED
    assert kept(view, asked, question)[0][0] == 4
    [row] = kept(view, spec(ref(tyres, **SAID), count("n")), question)
    assert row[:2] == (4, 8)
    assert figure(view, spec(ref(tyres), **SAID, filters=[LONG]), question) == 4


@pytest.mark.parametrize(
    ("works", "answer"),
    [
        (count("n"), 7),
        (count("n") | {"column": "hours"}, 7),
        (count("n", cond("hours", ">=", "1")), 7),
        (count("n", cond("hours", "<=", "4")), 4),
        # 3 for each of 4 tyres and 1 for each of 3 others.
        (of("sum", where(TYRE, n(3), n(1))), 15),
        (count("n") | {"aggregation": "count_distinct", "column": "machine_id"}, 3),
        (hours("h"), 31),
        (AVERAGE, 31 / 7),
        (hours("h") | {"aggregation": "max"}, 9),
        (hours("h") | {"aggregation": "last", "by": "day"}, 2),
    ],
)
def test_a_figure_of_any_kind_is_asked_of_and_then_counts_those_rows(works, answer):
    one = definition("a1", "재작업 지표", works)
    view, question = world(one, terms=of_term(LONG)), "재작업 지표는?"
    assert told(view, spec(ref(one), **SAID), question) == UNSETTLED
    assert kept(view, spec(ref(one), **SAID), question)[0][0] == pytest.approx(answer, abs=5e-4)


@pytest.mark.parametrize("own", [(REWORK, OIL), (cond("rework", "=", "N"),)])
def test_a_term_that_would_leave_one_number_is_told_as_such(own):
    """The rework rate of the document, and a rework of the person's that is not it: of these
    alone it is 1, or 0, whatever the data hold."""
    view = world(RATE, terms=of_term(*own))
    for asked in (spec(ref(RATE), **SAID), spec(ref(RATE, **SAID))):
        assert told(view, asked, ALONE) == CONSTANT


def test_told_that_all_it_says_leaves_one_number_the_writer_may_keep_a_part():
    """The reworks of oil, and those not known to be none: told of both as one, the one left is
    what the writer says of the rows, not asked of again."""
    view, not_n = world(RATE, terms=of_term(REWORK, OIL)), cond("rework", "!=", "N")
    asked = spec(ref(RATE, used_terms=["재작업"], filters=[not_n]))
    read = read_held(view, asked, ALONE, may_send_back=True)
    assert f"[{CONSTANT}]" in read.correction and "와 재작업, rework ≠ N\n" in read.correction
    again = spec(ref(RATE, filters=[not_n]))
    settled = read_held(view, again, ALONE, may_send_back=False, rows_told=read.rows_told)
    assert counted(view, settled, ALONE)[0][0] == 1.0  # of the rows here, not of any
    assert told(view, again, ALONE) == UNSETTLED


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
        assert told(view, spec(ref(RATE), **SAID, filters=[other]), ALONE) == UNSETTLED
    # Of those of oil or reworked, those of tyres or reworked are the reworked; of all, not: it
    # is asked of still, and of these alone the two are as many.
    rate = definition(
        "a4", "재작업 지표", count("a", {"any_of": [REWORK, OIL]}), count("b"), op="difference"
    )
    asked = spec(ref(rate, **SAID, filters=[{"any_of": [REWORK, TYRE]}]))
    assert told(world(rate), asked, "재작업 지표는?") == CONSTANT


def test_a_term_and_its_condition_do_not_settle_each_other_by_a_figure_called_so():
    """The question says the word in two names, the definition's and a figure's beside it. Both of
    what the spec writes say those rows, and each was the reason that the other was not asked of:
    the 17 hours of the 6 done were answered at once, for the 32 of all."""
    view, question = world(PER_DONE), "완료 건당 시간과 완료 건수는?"
    beside, said = count("완료 건수", DONE), {"used_terms": ["완료"]}
    asked = spec(ref(PER_DONE, "시간", filters=[DONE]), beside, **said)
    assert told(view, asked, question) == UNSETTLED
    assert kept(view, asked, question)[0][0] == pytest.approx(17 / 6, abs=5e-4)
    # Of the rows it asks about, the question says it: of the definition's too.
    alone = spec(ref(PER_DONE, "시간", filters=[DONE]), **said)
    assert figure(view, alone, "완료된 것만 완료 건당 시간은?") == pytest.approx(17 / 6, abs=5e-4)


def test_the_word_beside_the_name_may_be_of_a_figure_counted_by_it():
    """The document's 32 hours for the 2 reworks, or the 3 hours of these: the figure beside is
    called by other words and counts the rows the question says."""
    per = definition("b4", "재작업 건당 시간", hours("시간"), count("재작업 건수", REWORK))
    view, question = world(per), "재작업 건당 시간과 재작업한 수리의 수는?"
    asked = spec(ref(per), count("다시 한 건수", REWORK), **SAID)
    assert told(view, asked, question) == UNSETTLED
    assert kept(view, asked, question)[0][:2] == (1.5, 2)


def test_of_a_name_without_the_term_and_of_a_term_left_out_the_word_is_of_the_rows():
    """The question says the rows, and a figure beside is of them and called so: 17 hours of the
    6 done, for a definition whose name does not say them, and 15 of the 2 others."""
    others = cond("status", "!=", "done")
    per = definition("c4", "건당 시간", hours("h"), count("n", DONE))
    asked = spec(ref(per, filters=[DONE]), count("완료 건수", DONE), used_terms=["완료"])
    found = told(world(per), asked, "완료된 것만 놓고 건당 시간과 완료 건수는?")
    assert found[0][:2] == (pytest.approx(17 / 6, abs=5e-4), 6)
    left = definition("c5", "완료 제외 건당 시간", hours("h"), count("n", others))
    beside, said = count("완료 제외 건수", others), {"excluded_terms": ["완료"]}
    asked = spec(ref(left, filters=[others]), beside, **said)
    question = "완료 제외한 것만 놓고 완료 제외 건당 시간과 완료 제외 건수는?"
    assert told(world(left), asked, question)[0][:2] == (7.5, 2)


def test_a_term_the_question_says_of_no_rows_does_not_settle_its_own_condition():
    """Asked after another, the hours per repair done: the term of the whole question and its
    condition beside the id say one thing twice, and either alone is asked of. Said of the rows,
    it is of every figure, and so is the condition."""
    view = world(PER_DONE)
    asked = spec(ref(PER_DONE, filters=[DONE]), used_terms=["완료"])
    for question in ("그 값은?", "완료 건당 시간은?"):
        assert told(view, asked, question) == UNSETTLED
        assert kept(view, asked, question)[0][0] == pytest.approx(17 / 6)
    assert figure(view, asked, "완료된 것의 그 값은?") == pytest.approx(17 / 6)


def test_a_term_of_more_rows_than_the_figure_counts_is_asked_of_where_no_name_is_said():
    """3 repairs of 5 hours or more: of all 8, or of the 4 of 4 hours or more?"""
    share = definition("c1", "장시간비율", count("l", cond("hours", ">=", "5")), count("n"))
    view = world(share, terms=of_term(cond("hours", ">=", "4"), name="긴 수리"))
    said = {"used_terms": ["긴 수리"]}
    for asked in (spec(ref(share, **said)), spec(ref(share), **said)):
        assert told(view, asked, "그 값은?") == UNSETTLED
        assert kept(view, asked, "그 값은?")[0][:3] == (0.75, 3, 4)
        assert told(view, asked, "그중 긴 수리는?")[0][:3] == (0.75, 3, 4)


def test_a_term_is_the_definitions_own_of_the_rows_the_rest_leaves():
    """The tyres reworked, of all repairs: 1 of the 4 of tyres."""
    share = definition("c2", "타이어재작업비중", count("r", REWORK, TYRE), count("n"))
    view, question = world(share), "그 값은?"
    for asked in (
        spec(ref(share, **SAID), filters=[TYRE]),
        spec(ref(share), **SAID, filters=[TYRE]),
    ):
        assert told(view, asked, question)[0][:3] == (0.25, 1, 4)
    # Beside the id, which rows the tyres are is asked; the term is its own of them still.
    beside = spec(ref(share, **SAID, filters=[TYRE]))
    assert told(view, beside, question) == UNSETTLED
    assert kept(view, beside, question)[0][:3] == (0.25, 1, 4)


def test_a_share_that_is_one_number_of_every_row_and_the_term_that_is_its_own():
    """Every repair of 5 hours or more has its hours on record: 1 by the document, and of the
    rows of the term. Of those not reworked none is reworked: 0, and the term does not make it
    so, for of its rows there is none."""
    long, known = cond("hours", ">=", "5"), cond("hours", "is not null", "")
    held = definition("c6", "기록률", count("r", long, known), count("n", long))
    view = world(held, terms=of_term(known, name="기록"))
    for question, *beside in (
        ("기록률은?",),
        ("그 값은?",),
        ("기록률과 기록 건수는?", count("기록 건수")),
    ):
        asked = spec(ref(held), *beside, used_terms=["기록"])
        assert figure(view, asked, question) == 1
        assert [code for code, _ in noted(view, asked, question)] == ["held.restated"]
    none = single(of("avg", where(REWORK, n(1), n(0)), "n", cond("rework", "=", "N")))
    for asked in (spec(ref(none), **SAID), spec(ref(none, **SAID))):
        assert told(world(none), asked, ALONE) == CONSTANT
        assert figure(world(none), spec(ref(none)), ALONE) == 0


def test_a_term_left_out_beside_the_name_says_the_rows():
    """29 hours of the others, of 32: said in the name alone, it is asked of."""
    held = definition("c3", "재작업 라인의 시간", hours("h"))
    view, said = world(held), {"excluded_terms": ["재작업"]}
    for asked in (spec(ref(held, **said)), spec(ref(held), **said)):
        assert figure(view, asked, "재작업을 뺀 재작업 라인의 시간은?") == 29.0
        assert told(view, asked, "재작업 라인의 시간은?") == UNSETTLED


def test_a_name_holds_the_terms_it_says_and_no_other_of_their_rows():
    again = concept("다시 고침", REWORK)
    held = {RATE.id: RATE}
    found = names_own(world(RATE), held, [RATE], "재작업률은?", [REWORKED, again])
    assert found == [REWORKED]


def test_a_term_a_figure_says_already_is_not_said_of_it_twice():
    view = world(RATE)
    asked = spec(ref(RATE), count("재작업 건수", used_terms=["재작업"]), **SAID)
    read = read_held(view, asked, "재작업률과 재작업 건수는?", may_send_back=False)
    assert read.spec.used_terms == [] and read.spec.measures[1].used_terms == ["재작업"]


def test_asked_which_the_writer_leaves_the_term_out_or_writes_its_condition():
    view = world(RATE, terms=of_term(LONG))
    first = spec(ref(RATE, "재작업률"), **SAID)
    found, readings = answered(view, ALONE, first, spec(ref(RATE, "재작업률")))
    assert (found.rows, readings) == ([["0.25", "2", "8"]], 2)
    assert "defined.unlisted" in codes(found)  # the term's condition is not in the answer
    for left, said in (({}, "defined.unlisted"), (SAID, "defined.conditions")):
        again = spec(ref(RATE, "재작업률"), filters=[LONG], **left)
        found, readings = answered(view, ALONE, first, again)
        assert (found.rows, readings) == ([["0.142857", "1", "7"]], 2)
        assert said in codes(found)  # left in, the term is said to be what was counted
    found, readings = answered(view, ALONE, first)
    assert (found.rows, readings) == ([["0.142857", "1", "7"]], 2)
    assert "defined.conditions" in codes(found)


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


OF_REWORK = AVERAGE | {"label": "재작업의 평균 시간"}


@pytest.mark.parametrize(
    "asked",
    [
        # Of the average it is said, by its label or by what it is held to.
        spec(ref(RATE), OF_REWORK, **SAID),
        spec(ref(RATE, **SAID), OF_REWORK | SAID),
        spec(ref(RATE, **SAID), AVERAGE | SAID, count("전체 건수")),
        spec(ref(RATE, **SAID), AVERAGE | {"filters": [LONG]}),
        # By neither, it may be said of either.
        spec(ref(RATE), AVERAGE, **SAID),
    ],
)
def test_said_of_a_figure_beside_it_is_asked_of_but_of_a_share(asked):
    """The document's rework rate, 0.25, and the average hours of the person's reworks, 31 over 7,
    or the rate of these too, 1 of 7."""
    question = "재작업률과 재작업의 평균 시간, 전체 건수는?"
    view = world(RATE, terms=of_term(LONG))
    assert told(view, asked, question) == UNSETTLED
    again = spec(ref(RATE, "재작업률"), OF_REWORK | SAID)
    found, readings = answered(view, question, asked, again)
    assert ([float(x) for x in found.rows[0][:2]], readings) == ([0.25, pytest.approx(31 / 7)], 2)
    # What the rate is a share of is its own; of rows of another kind too, it is asked of.
    if "재작업의 평균 시간" in [m.label for m in asked.measures]:
        assert told(world(RATE), asked, question)[0][:2] == (0.25, 1.5)
        assert told(world(RATE, terms=of_term(WIDER)), asked, question) == UNSETTLED


def test_said_of_a_figure_beside_what_is_counted_so_is_of_the_term_too():
    """Of the repairs done, 2 of 6 are reworks, and 17 hours over the 6."""
    rate = definition("a4", "수리 재작업률", count("재작업", REWORK), count("전체 수리"))
    view = world(rate, terms=of_term(DONE, name="수리"))
    average, said = AVERAGE | {"label": "수리의 평균 시간"}, {"used_terms": ["수리"]}
    question = "수리 재작업률과 수리의 평균 시간은?"
    for asked in (spec(ref(rate), average, **said), spec(ref(rate, **said), average | said)):
        assert told(view, asked, question) == UNSETTLED
        [row] = kept(view, asked, question)
        assert row[:2] == (pytest.approx(1 / 3), pytest.approx(17 / 6))


@pytest.mark.parametrize(
    "question", ["전체 건수도 보여줘", "라인별로 나눠줘", "What is the rework rate?"]
)
def test_of_a_question_that_does_not_say_the_name_it_is_a_word_of_the_name_all_the_same(question):
    """Asked after "재작업률은?", or by a name in another language: what the calculation does not
    say is asked, not counted as 1 of the 7 long. What it counts by is read by the rows."""
    english = TextForm(label="rework rate", origin="generated", basis="b")
    said = DocumentDefinition(word=RATE.term, meaning="", document_id="guide", i18n={"en": english})
    by_name = RATE.model_copy(update={"id": document_id("guide", RATE.term)})
    for own, answer in ((LONG, UNSETTLED), (REWORK, 0.25)):
        view = world(by_name, terms=of_term(own))
        view._document_definitions = [said]
        for asked in (
            spec(ref(by_name), **SAID),
            spec(ref(by_name, **SAID)),
            spec(ref(by_name, **SAID), count("전체 건수")),
        ):
            assert figure(view, asked, question) == answer
    # Nor is what it does not say read as a condition where the rows are said to be of it.
    view = world(RATE, terms=of_term(LONG))
    assert figure(view, spec(ref(RATE), **SAID), "재작업만 보면?") == UNSETTLED


@pytest.mark.parametrize(
    "question", ["라인별 재작업 비중은?", "재작업이 몇 퍼센트인지 라인별로 보여줘"]
)
def test_asked_after_it_by_other_words_what_it_is_a_share_of_is_its_own(question):
    """Of each line's repairs the document's rate (0.4 and 0), as where its name is said, and
    what the term says of a figure beside. A term of more rows than the share's may be the rows
    it is asked of: 2 of the 2 so far."""
    view = world(RATE, terms=of_term(WIDER))
    assert told(view, spec(ref(RATE), **SAID), question) == UNSETTLED
    assert kept(view, spec(ref(RATE, **SAID)), question)[0][0] == 1.0
    view = world(RATE)
    for asked in (spec(ref(RATE), **SAID), spec(ref(RATE, **SAID))):
        by_line = asked.model_copy(
            update={"dimensions": spec(count("n"), dimensions=LINES).dimensions}
        )
        assert [row[:2] for row in told(view, by_line, question)] == [("L1", 0.4), ("L2", 0.0)]
    [row] = told(view, spec(ref(RATE), count("재작업 건수"), **SAID), question)
    assert row[:2] == (0.25, 2)
    assert told(view, spec(ref(RATE), count("건수"), **SAID), question) == BESIDE


def test_a_term_that_leaves_a_difference_of_nothing_is_told_so_wherever_it_is_said():
    """2 less 8, and of the rows of the term 2 less 2: told so where these are said to be, in
    the name alone, beside it of a figure that is of the term, and where no name is said."""
    less = definition("b3", "재작업 차이", count("a", REWORK), count("b"), op="difference")
    # A name that no text is of says nothing.
    view = world(less, terms=[concept("재작업", REWORK, synonyms=["(%)"])])
    beside = [hours("재작업 시간"), AVERAGE]
    for question, others in (
        ("재작업 차이는?", []),
        ("재작업 건의 재작업 차이는?", []),
        ("재작업 차이와 재작업 건의 시간과 평균 시간은?", beside),
        ("재작업 건의 재작업 차이와 평균 시간은?", beside[1:]),
        ("재작업이 얼마나 다른지?", []),
        ("그 값은?", []),
    ):
        for asked in (spec(ref(less, **SAID), *others), spec(ref(less), *others, **SAID)):
            assert told(view, asked, question) == CONSTANT, question
        assert figure(view, spec(ref(less), *others), question) == -6


@pytest.mark.parametrize(
    "question",
    [
        "다시 손본 것만 놓고 재작업 건당 시간과 재작업 건수는?",
        "재작업한 것만 놓고 재작업 건당 시간과 재작업 건수는?",
        "재작업 건당 시간과 재작업 건수는?",
    ],
)
def test_a_figure_beside_of_the_term_does_not_say_which_the_definition_is_asked_of(question):
    """The document's 32 hours for the 2 reworks, or the 3 hours of these; beside, the 2 reworks
    either way. The rows may be said by other words, by the term's or not at all, and a figure
    called by the term, or held to it, once left the definition on every row unasked."""
    per = definition("b4", "재작업 건당 시간", hours("시간"), count("재작업 건수", REWORK))
    view = world(per)
    for beside in (count("재작업 건수"), count("재작업 건수", REWORK)):
        for asked in (
            spec(ref(per), beside, **SAID),
            spec(ref(per, **SAID), beside),
            spec(ref(per, **SAID), beside | SAID),
        ):
            assert told(view, asked, question) == UNSETTLED
            assert kept(view, asked, question)[0][0] == 1.5
        assert told(view, spec(ref(per), beside | SAID), question)[0][:2] == (16.0, 2)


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
    # Which of the figures each is of is told of first where a definition may not be of it.
    of_rate, of_share = (f'{{"definition": "{d.id}"}} (\'{d.term}\')' for d in (RATE, share))
    assert asked_of(world(RATE, share), asked, "재작업률과 완료비중, 그 건수는?") == [
        f"- measures[0]: {of_rate}와 완료",
        f"- measures[1]: {of_share}와 재작업",
    ]
    assert asked_of(world(RATE), spec(ref(RATE), count("건수"), **SAID), "재작업률과 건수는?") == [
        "- '재작업': 정의 '재작업률'(measures[0]), 옆 수치 '건수'"
    ]
    view = world(DONE_RATE, terms=[*of_term(LONG), concept("완료", OIL)])
    both = spec(ref(DONE_RATE), used_terms=["완료", "재작업"])
    assert asked_of(view, both, "완료재작업률은?") == [
        f'- measures[0]: {{"definition": "{DONE_RATE.id}"}} (\'완료재작업률\')와 완료, 재작업'
    ]


def test_a_figure_that_says_the_rows_itself_is_not_asked_of():
    for own in ({"filters": [REWORK]}, {"filters": [REWORK, L1]}, SAID):
        asked = spec(ref(RATE), count("건수") | own, **SAID)
        [row] = told(world(RATE), asked, "재작업률과 그 건수는?")
        assert row[:2] == (0.25, 2)
        # Nor is another definition: of the 2 reworks 1 is of a tyre. By the term alone, which
        # the question says in the name of the first, it is.
        asked = spec(ref(RATE), ref(TYRES, "y", **own), **SAID)
        view, question = world(RATE, TYRES), "재작업률과 타이어비중은?"
        [row] = kept(view, asked, question) if own == SAID else told(view, asked, question)
        assert row[:2] == (0.25, 0.5)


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


def test_another_definition_beside_is_asked_of_as_one_alone_is():
    """4 of 8 are of tyres, 1 of the 2 reworks; 32 hours of 8 repairs, 3 of the 2 reworks. The
    rate's own term is no other's, whatever the writer calls the figure."""
    view, question = world(RATE, TYRES, PER_DONE), "재작업률과 타이어비중은?"
    for label in ("타이어비중", "재작업 중 타이어비중"):
        asked = spec(ref(RATE), ref(TYRES, label), **SAID)
        assert told(view, asked, question) == UNSETTLED
        assert kept(view, asked, question)[0][:2] == (0.25, 0.5)
    apart = spec(ref(RATE, **SAID), ref(TYRES, "y"))
    assert told(view, apart, question)[0][:2] == (0.25, 0.5)
    # Its own name says the term, and its calculation does not hold it.
    per = definition("67", "재작업 건당 시간", hours("h"), count("재작업 건수"))
    view, asked = world(RATE, per), spec(ref(RATE), ref(per, "y"), **SAID)
    for question in ("재작업률과 재작업 건당 시간은?", "재작업만 보면?"):
        assert told(view, asked, question) == UNSETTLED
        assert kept(view, asked, question)[0][:2] == (0.25, 1.5)
    # Both hold it, by a name that says it or not: each is as the document counts it.
    [row] = told(
        world(RATE, PER_REWORK),
        spec(ref(RATE), ref(PER_REWORK, "y"), **SAID),
        "재작업률과 재작업 1건당 수리 건수는?",
    )
    assert row[:2] == (0.25, 4.0)
    other = definition("a6", "불량률", count("f", REWORK), count("n"))
    both, asked = world(RATE, other), spec(ref(RATE), ref(other, "불량률"), **SAID)
    assert told(both, asked, "재작업률과 불량률은?")[0][:2] == (0.25, 0.25)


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
    [row] = told(world(RATE), asked, "타이어의 재작업률과 그 건수는?")
    assert row[:2] == (0.25, 1)
    # Of the one the calculation counts by, the other it does not hold.
    held = definition("a7", "타이어재작업률", count("r", REWORK), count("t"))
    asked = spec(ref(held), count("타이어 재작업 건수"), used_terms=["재작업", "타이어"])
    assert told(world(held), asked, "타이어재작업률과 그 건수는?") == UNSETTLED
    assert kept(world(held), asked, "타이어재작업률과 그 건수는?")[0][:2] == (0.25, 1)


def test_a_term_of_a_question_that_counts_over_its_groups():
    """The rework rate of each line (0.4 and 0), averaged."""
    over = {"measures": [ref(RATE, "r")], "dimensions": LINES}
    mean = {"aggregation": "avg", "table": "over", "column": "m0", "label": "평균"}
    question = "라인별 재작업률의 평균은?"
    assert figure(world(RATE), spec(mean, over=over, **SAID), question) == 0.2
    # A line of no rework is one of the lines, or none: not as a figure's own condition leaves it.
    counted = over | {"measures": [ref(RATE, "r"), count("재작업 건수")]}
    assert told(world(RATE), spec(mean, over=counted, **SAID), question) == CONSTANT


def test_what_a_question_over_its_groups_may_leave_out_is_of_its_own_words():
    """The terms are the outer query's, and counted within the inner one."""
    over = {"measures": [ref(RATE, "r")], "dimensions": LINES}
    mean = {"aggregation": "avg", "table": "over", "column": "m0", "label": "평균"}
    asked = spec(mean, over=over, used_terms=["타이어"], excluded_terms=["재작업"])
    read = read_held(world(RATE), asked, "타이어의 라인별 재작업률의 평균은?", may_send_back=True)
    assert read.correction.startswith(f"[{CONSTANT}]")
    left = read.rows_told.without
    assert (left.used_terms, left.excluded_terms, left.over) == (["타이어"], [], asked.over)


def test_what_the_writer_may_leave_out_is_what_it_is_told_of_alone():
    asked = spec(ref(PER_DONE), used_terms=["완료"], filters=[L1])
    told_of = read_held(world(PER_DONE), asked, "그 값은?", may_send_back=True).rows_told
    assert told_of.definitions == {PER_DONE.id}
    assert (told_of.without.used_terms, told_of.without.filters) == ([], asked.filters)
    # Of a figure beside, no definition is told of: neither reading of it is in doubt.
    asked = spec(ref(RATE), count("전체 수리 건수"), **SAID)
    read = read_held(world(RATE), asked, "재작업률과 전체 수리 건수는?", may_send_back=True)
    assert read.correction.startswith(f"[{BESIDE}]")
    assert read.rows_told.definitions == frozenset()
