"""The words of a calculation's name in a question (core/query/restated_rows.py, 1). A term
that is one of them is the definition's own only where its calculation counts by it: what the
calculation does not hold still narrows it where the knowledge or the document calls what it
counts over so, and is asked where nothing does: it may be what the document says by another
column. Taken off the whole question, it is not lost of the figures beside, nor is what is said
of these said of the definition."""

import pytest
from test_query_semantics import join
from test_restated_numbers import n, of, single, where
from test_restated_rows import (
    ALONE,
    CONSTANT,
    DONE,
    DONE_RATE,
    L1,
    OIL,
    PER_DONE,
    PER_REPAIR,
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
    definition,
    figure,
    hours,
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


def of_concept(view, *names, table="plant.repairs", columns=("repair_id",), identity=True):
    """`view`, a row of the table, or a value of a column of it, an instance of a concept."""
    binding = {"table": table, "columns": [*columns], "identity": identity}
    label, *synonyms = names
    concept_ = Concept(name="thing", label=label, synonyms=synonyms, bindings=[binding])
    return view.model_copy(update={"concepts": [concept_]})


@pytest.mark.parametrize(
    ("label", "names", "answer"),
    [
        # Whether the hours are of every repair, or of those the person calls so, is not said.
        ("n", [], NAME),
        ("n", ["작업", "정비"], NAME),
        ("n", ["정비", "수리"], 17 / 6),
        ("수리 건수", [], 17 / 6),
    ],
)
def test_what_a_calculation_of_no_condition_counts_over_is_said(label, names, answer):
    """The hours per repair, a repair one that is done: 17 over 6, not 32 over 8, where a row of
    the table is a repair to the knowledge, or the document calls what it counts so."""
    per = definition("a3", "수리 건당 시간", hours("h"), count(label))
    view = world(per, terms=of_term(DONE, name="수리"))
    view = of_concept(view, *names) if names else view
    for asked in (spec(ref(per), used_terms=["수리"]), spec(ref(per, used_terms=["수리"]))):
        assert figure(view, asked, "수리 건당 시간은?") == answer


@pytest.mark.parametrize(
    ("over", "under", "answer"),
    [
        # All there are, which the rest are counted over, are called repairs: of those done, 2
        # of 6 are reworks.
        ("재작업한 수리", "전체 수리", 1 / 3),
        ("재작업", "전체 수리", 1 / 3),
        ("재작업", "전체 수리 건수(취소 포함)", 1 / 3),
        # One of some of them is, or none: the document may call a repair what it counts by
        # another column.
        ("수리 중 재작업", "전체", NAME),
        ("a", "b", NAME),
        # Nor where the label only speaks of repairs, or is a word they are the end of.
        ("재작업", "전체 건수(수리 포함)", NAME),
        ("재작업", "수리를 포함한 전체 건수", NAME),
        ("재작업", "수리 여부와 상관없는 모든 건수", NAME),
        # Nor is a figure called so by the definition's own name.
        ("수리 재작업률의 분자", "수리 재작업률의 분모", NAME),
        # Nor where the document counts by its own condition what it calls a repair and no more.
        ("수리", "전체 수리", NAME),
        ("수리 건수", "전체 수리", NAME),
    ],
)
def test_figures_of_other_rows_are_of_the_term_where_the_rows_are_called_so(over, under, answer):
    rate = definition("a4", "수리 재작업률", count(over, REWORK), count(under))
    view = world(rate, terms=of_term(DONE, name="수리", synonyms=["정비"]))
    question, said = "수리 재작업률은?", {"used_terms": ["수리"]}
    assert figure(view, spec(ref(rate), **said), question) == answer
    assert figure(view, spec(ref(rate, **said)), question) == answer
    if answer != NAME:
        [row] = told(view, spec(count("n"), ref(rate), **said), "그 건수와 수리 재작업률은?")
        assert row[:2] == (6, pytest.approx(answer, abs=5e-4))
        assert noted(view, spec(ref(rate), **said), question) == []
    # Said outside of the name too, or after it in a question that does not name it.
    for again in (
        "수리 중 수리 재작업률은?",
        "수리 재작업률은? 수리가 늘었는지 보려고 해.",
        "수리만 보면?",
    ):
        assert figure(view, spec(ref(rate), **said), again) == answer
        assert figure(view, spec(ref(rate, **said)), again) == answer


def test_a_label_that_is_the_name_of_another_definition_asked_says_the_term():
    """Of the 6 repairs done 2 are reworks: the rate is over the "수리 건수", asked beside it."""
    rate = definition("a4", "수리 재작업률", count("재작업", REWORK), count("수리 건수"))
    repairs = definition("a8", "수리 건수", count("n"))
    view, said = world(rate, repairs, terms=of_term(DONE, name="수리")), {"used_terms": ["수리"]}
    for asked in (
        spec(ref(rate), ref(repairs, "y"), **said),
        spec(ref(rate, **said), ref(repairs, "y", **said)),
    ):
        [row] = told(view, asked, "수리 재작업률과 수리 건수는?")
        assert row[:2] == (pytest.approx(1 / 3), 6)


def test_a_name_the_question_says_by_another_word_of_its_concept_says_the_term():
    """The guide writes "수리", the person "정비", and they are one concept's names."""
    rate = definition("a4", "수리 재작업률", count("재작업", REWORK), count("전체"))
    repair = Concept(name="repair", label="수리", synonyms=["정비"])
    view = world(rate, terms=of_term(DONE, name="정비")).model_copy(update={"concepts": [repair]})
    for asked in (spec(ref(rate), used_terms=["정비"]), spec(ref(rate, used_terms=["정비"]))):
        assert told(view, asked, "정비 재작업률은?") == NAME


def test_what_is_counted_over_is_of_the_term_it_is_called_by():
    """The hours of rework for each repair: 3 over the 6 done, by the person's word for one, not
    over the 8 of the document. By line, with the term of the reworked, and over machines."""
    per = definition("a5", "수리당 재작업 시간", hours("재작업 시간", REWORK), count("수리 건수"))
    view = world(per, terms=[*of_term(DONE, name="수리"), REWORKED])
    question = "수리당 재작업 시간은?"
    for said in (["수리"], ["재작업", "수리"]):
        for asked in (spec(ref(per), used_terms=said), spec(ref(per, used_terms=said))):
            assert figure(view, asked, question) == 0.5
    by_line = told(view, spec(ref(per), dimensions=LINES, used_terms=["수리"]), question)
    assert [row[:2] for row in by_line] == [("L1", 0.75), ("L2", 0.0)]
    machines = count("장비 수") | {"aggregation": "count_distinct", "column": "machine_id"}
    per = definition("a5", "장비당 재작업 시간", hours("재작업 시간", REWORK), machines)
    view = world(per, terms=[concept("장비", on_machine("site", "=", "A"), on="plant.machines")])
    assert figure(view, spec(ref(per), used_terms=["장비"]), "장비당 재작업 시간은?") == 1.0


def test_rows_chosen_by_a_condition_are_not_all_there_are_to_count_over():
    """Repairs of tyres called "수리 건수" may be what the document calls a repair. The rows that
    have a value in a column counted are not chosen by it."""
    asked, question = {"used_terms": ["수리"]}, "수리 재작업률은?"
    over_all = count("수리 건수") | {"column": "hours"}
    chosen = of("sum", where(TYRE), "수리 건수")
    for under, top, answer in (
        (count("수리 건수", TYRE), [TYRE], NAME),
        (chosen, [], NAME),
        (over_all, [], 1 / 3),
    ):
        rate = definition("a4", "수리 재작업률", count("재작업", REWORK, *top), under)
        view = world(rate, terms=of_term(DONE, name="수리"))
        assert figure(view, spec(ref(rate), **asked), question) == answer


@pytest.mark.parametrize(
    ("over", "under"),
    [("긴 수리", "수리 건수"), ("긴 수리", "전체 수리"), ("긴 것", "수리"), ("a", "b")],
)
def test_a_condition_every_figure_has_may_be_what_the_document_calls_so(over, under):
    """The document's repairs are those of oil, 2 of 4 of them of 5 hours or more, the person's
    those done, 1 of 6: 1 of 3, of both, is the number of neither, whichever are called so."""
    long = definition(
        "a6", "수리 장시간비율", count(over, OIL, cond("hours", ">=", "5")), count(under, OIL)
    )
    view, said = world(long, terms=of_term(DONE, name="수리")), {"used_terms": ["수리"]}
    question = "수리 장시간비율은?"
    for asked in (spec(ref(long), **said), spec(ref(long, **said))):
        assert told(view, asked, question) == told(view, asked, "그 값은?") == NAME
    assert figure(view, spec(ref(long), filters=[DONE], **said), question) == 1 / 3
    assert figure(view, spec(ref(long)), question) == 0.5


@pytest.mark.parametrize(
    ("a_row", "under", "answer"),
    [
        # The count the document calls repairs is of those of oil, not the person's, the done:
        # whatever a row of the table is to the knowledge.
        ("기록", count("수리 건수", OIL), NAME),
        ("수리", count("수리 건수", OIL), NAME),
        # What more it says may be what it is counted by, or may not: the writer's to read.
        ("기록", count("오일 수리 건수", OIL), NAME),
        ("수리", count("오일 수리 건수", OIL), NAME),
        # Those done are some of the document's, done or open, and of all there are: 17 over 6.
        ("기록", count("수리 건수", cond("status", "in", ["done", "open"])), 17 / 6),
        ("기록", count("수리 건수"), 17 / 6),
    ],
)
def test_a_figure_of_the_same_rows_called_by_the_term_alone_says_which_they_are(
    a_row, under, answer
):
    """The hours for each repair, both of the same rows."""
    per = definition("a7", "수리당 시간", hours("시간", *under["filters"]), under)
    view = of_concept(world(per, terms=of_term(DONE, name="수리")), a_row)
    said = {"used_terms": ["수리"]}
    for asked in (spec(ref(per), **said), spec(ref(per, **said))):
        found = figure(view, asked, "수리당 시간은?")
        assert found == (answer if answer == NAME else pytest.approx(answer))


def test_rows_called_by_the_term_alone_are_the_documents_among_all_there_are_too():
    """The document's "수리 건수", those of oil, over the "전체 수리": all are of the person's
    word, but the first are what the document means by it."""
    said, question = {"used_terms": ["수리"]}, "수리 비중은?"
    for over, answer in (("수리 건수", NAME), ("오일 수리 건수", 3 / 6)):
        share = definition("a6", "수리 비중", count(over, OIL), count("전체 수리"))
        view = world(share, terms=of_term(DONE, name="수리"))
        for asked in (spec(ref(share), **said), spec(ref(share, **said))):
            assert figure(view, asked, question) == answer


@pytest.mark.parametrize("label", ["재작업률", "재작업 비중", "비율"])
@pytest.mark.parametrize("most", [1, 100])
def test_a_rate_written_as_one_average_says_of_which_rows_the_term_is_by_no_label(label, most):
    """The average of 1 where reworked, else 0, is one number of the reworked and of all: by the
    definition's name, or by a word more, it is not said that all are of the person's."""
    rate = single(of("avg", where(REWORK, n(most), n(0))))
    rate = rate.model_copy(
        update={"measures": [rate.measures[0].model_copy(update={"label": label})]}
    )
    view = world(rate, terms=of_term(LONG))
    for asked in (
        spec(ref(rate), **SAID),
        spec(ref(rate, **SAID)),
        spec(ref(rate), dimensions=LINES, **SAID),
        spec(ref(rate, **SAID), count("전체 건수")),
    ):
        assert told(view, asked, "재작업률과 전체 건수는?") == NAME
    # Its condition written too, of the 7 repairs of 2 hours or more 1 is a rework.
    asked = spec(ref(rate), **SAID, filters=[LONG])
    assert figure(view, asked, ALONE) == pytest.approx(most / 7, abs=5e-4)
    found, readings = answered(view, ALONE, spec(ref(rate, "재작업률"), **SAID), spec(ref(rate)))
    assert ([float(x) for x in found.rows[0]], readings) == ([most / 4], 2)


def test_one_figure_called_by_the_term_alone_and_counted_by_another_column_is_asked():
    """The document's reworks are the 2 marked so, the person's the 7 of 2 hours or more: the one
    that is both is the number of neither."""
    view, question = world(WORKS, terms=of_term(LONG)), "재작업 건수는?"
    beside = spec(ref(WORKS, **SAID), count("n"))
    for asked in (spec(ref(WORKS), **SAID), spec(ref(WORKS, **SAID)), beside):
        assert told(view, asked, question) == NAME
        assert told(view, asked, "그 값은?") == NAME
    assert figure(view, spec(ref(WORKS), **SAID, filters=[LONG]), question) == 1
    # What more a name says ("all", "monthly", "tyre") tells nothing of what else it counts by,
    # nor does what the knowledge calls a row of the table.
    names = ("재작업 건수", "총 재작업 건수", "월 재작업 인원", "타이어 재작업 건수", "재작업 지표")
    for name in names:
        tyres = definition("a1", name, count("n", TYRE))
        view, asked = world(tyres, terms=of_term(LONG)), spec(ref(tyres), **SAID)
        for of_rows in (view, of_concept(view, "재작업")):
            assert figure(of_rows, asked, f"{name}는?") == NAME


# What it counts over, by the knowledge.

MACHINES = {"table": "plant.machines", "columns": ["machine_id"], "identity": True}
THEIR_REPAIRS = {"table": "plant.repairs", "columns": ["machine_id"]}
SITE_A = on_machine("site", "=", "A")


def machines(*bindings, conditions=(SITE_A,)):
    """A machine of the person's: one of site A. One of the knowledge's, by its bindings."""
    concept_ = Concept(name="machine", label="장비", bindings=[*bindings])
    terms = [concept("장비", *conditions, on="plant.machines")]
    return lambda *defs: world(*defs, terms=terms).model_copy(update={"concepts": [concept_]})


@pytest.mark.parametrize(
    ("bindings", "answer"),
    [
        # The hours of rework of the machines of site A over how many of them are repaired.
        ([MACHINES, THEIR_REPAIRS], 1.0),
        # A repair's machine is not said to be one, nor of which machines the person's are some.
        ([MACHINES], NAME),
        ([THEIR_REPAIRS], NAME),
        ([MACHINES, THEIR_REPAIRS | {"columns": ["repair_id"]}], NAME),
        ([MACHINES, THEIR_REPAIRS | {"columns": ["machine_id", "repair_id"]}], NAME),
    ],
)
def test_what_is_counted_once_each_is_of_the_concept_the_knowledge_says(bindings, answer):
    each = count("n") | {"aggregation": "count_distinct", "column": "machine_id"}
    per = definition("a5", "장비당 재작업 시간", hours("시간", REWORK), each)
    view = machines(*bindings)(per)
    for asked in (spec(ref(per), used_terms=["장비"]), spec(ref(per, used_terms=["장비"]))):
        assert figure(view, asked, "장비당 재작업 시간은?") == answer
    # Of a machine by its name alone, by no key of it, nothing is said.
    named_ = each | {"column": "item"}
    per = definition("a5", "장비당 재작업 시간", hours("시간", REWORK), named_)
    asked = spec(ref(per), used_terms=["장비"])
    assert figure(machines(*bindings)(per), asked, "장비당 재작업 시간은?") == NAME


@pytest.mark.parametrize(
    ("counted", "answer"),
    [
        # How many machines there are repairs of is called so: of those of site A, as above.
        ({"aggregation": "count_distinct", "column": "machine_id"}, 1.0),
        # A repair is no machine, whatever the document calls the count of them.
        ({}, NAME),
        ({"aggregation": "count_distinct", "column": "repair_id"}, NAME),
        ({"aggregation": "count_distinct", "column": "item"}, NAME),
    ],
)
def test_what_the_document_calls_so_is_of_the_table_the_persons_are_some_of(counted, answer):
    under = count("전체 장비 수") | counted
    per, all_ = (
        definition("a5", "장비당 재작업 시간", hours("시간", REWORK), under),
        definition("a6", "전체 장비 수", under),
    )
    view = machines(MACHINES)(per, all_)
    for asked in (spec(ref(per), used_terms=["장비"]), spec(ref(per, used_terms=["장비"]))):
        assert figure(view, asked, "장비당 재작업 시간은?") == answer
    # Of the one number there is, how many of site A there are repairs of.
    asked = spec(ref(all_), used_terms=["장비"])
    assert figure(view, asked, "전체 장비 수는?") == (answer if answer == NAME else 2)


@pytest.mark.parametrize(
    ("pairs", "column", "names_one"),
    [
        ([("machine_id", "machine_id")], "machine_id", True),
        ([("kind", "machine_id")], "kind", True),
        ([("kind", "machine_id")], "machine_id", False),
        # One of the two columns that name a machine together names none.
        ([("machine_id", "machine_id"), ("kind", "line")], "machine_id", False),
    ],
)
def test_a_column_names_what_it_alone_is_joined_to(pairs, column, names_one):
    under = count("전체 장비 수") | {"aggregation": "count_distinct", "column": column}
    per = definition("a5", "장비당 재작업 시간", hours("시간", REWORK), under)
    view = machines()(per)
    view = view.model_copy(update={"joins": [join("plant.repairs", "plant.machines", *pairs)]})
    asked = spec(ref(per, used_terms=["장비"]))
    refused = read_held(view, asked, "장비당 재작업 시간은?", may_send_back=False).refused
    assert (refused is None) == names_one and (refused is None or refused[0] == NAME)
    # Of the machines, it is no count of repairs, whatever the document calls it.
    under["label"] = "수리 수"
    per = definition("a5", "수리당 재작업 시간", hours("시간", REWORK), under)
    view = world(per, terms=of_term(DONE, name="수리"))
    assert told(view, spec(ref(per, used_terms=["수리"])), "수리당 재작업 시간은?") == NAME


@pytest.mark.parametrize(
    "bindings",
    [
        # The knowledge calls a repair a machine, and the person's are rows of the machines.
        [{"table": "plant.repairs", "columns": ["repair_id"], "identity": True}],
        [
            {"table": "plant.repairs", "columns": ["repair_id"], "identity": True},
            {"table": "plant.machines", "columns": ["machine_id"]},
        ],
    ],
)
def test_the_concept_is_of_the_table_whose_rows_the_persons_are_some_of(bindings):
    """Nor is the calculation's own name what it calls the figure it counts over."""
    for name in ("장비당 재작업 시간", "재작업 시간당 장비"):
        per = definition("a5", name, hours("시간", REWORK), count("n"))
        view = machines(*bindings)(per)
        assert told(view, spec(ref(per), used_terms=["장비"]), f"{name}는?") == NAME
    each = count("n") | {"aggregation": "count_distinct", "column": "machine_id"}
    per = definition("a5", "재작업 시간당 장비", hours("시간", REWORK), each)
    view = machines()(per)
    assert told(view, spec(ref(per), used_terms=["장비"]), "재작업 시간당 장비는?") == NAME


def test_a_ratio_counts_over_what_it_is_divided_by():
    """The hours of rework per machine are of machines; the machines per hour of it are not
    counted over them, nor is what one number less another is, where one is not."""
    each = count("n") | {"aggregation": "count_distinct", "column": "machine_id"}
    of_rework = hours("시간", REWORK)
    view = machines(MACHINES, THEIR_REPAIRS)
    for figures, op, answer in (
        ((of_rework, each), "ratio", 1.0),
        ((each, of_rework), "ratio", NAME),
        ((of_rework, each), "difference", NAME),
    ):
        number = definition("a5", "장비 지표", *figures, op=op)
        asked = spec(ref(number), used_terms=["장비"])
        assert figure(view(number), asked, "장비 지표는?") == answer


@pytest.mark.parametrize(
    ("works", "answer"),
    [
        # All there are, or those with a value in a column: the person's word says which.
        (count("n"), 7),
        (count("n") | {"column": "hours"}, 7),
        # Those of an hour or more, which the person's of 2 or more are some of.
        (count("n", cond("hours", ">=", "1")), 7),
        # Of 4 hours or less, not all the person's are: 4 is the number of neither.
        (count("n", cond("hours", "<=", "4")), NAME),
        # 3 for a tyre and 1 for any other is a choice of rows as well.
        (of("sum", where(TYRE, n(3), n(1))), NAME),
        # How many machines there are repairs of, and the person's alone: 3.
        (count("n") | {"aggregation": "count_distinct", "column": "machine_id"}, 3),
        # What the hours of all there are, their average, the most and the last are of is not said.
        (hours("h"), NAME),
        (AVERAGE, NAME),
        (hours("h") | {"aggregation": "max"}, NAME),
        (hours("h") | {"aggregation": "last", "by": "day"}, NAME),
    ],
)
def test_one_figure_is_of_the_term_where_the_persons_are_some_of_what_it_counts(works, answer):
    for name in ("재작업 합계", "재작업 지표"):
        one = definition("a1", name, works)
        view = world(one, terms=of_term(LONG))
        assert figure(view, spec(ref(one), **SAID), f"{name}는?") == answer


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
    # Of those of oil or reworked, those of tyres or reworked are the reworked; of all, not.
    rate = definition(
        "a4", "재작업 지표", count("a", {"any_of": [REWORK, OIL]}), count("b"), op="difference"
    )
    asked = spec(ref(rate, **SAID, filters=[{"any_of": [REWORK, TYRE]}]))
    assert told(world(rate), asked, "재작업 지표는?") == NAME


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
def test_said_of_a_figure_beside_it_is_still_a_word_of_the_name(asked):
    """The document's rework rate, 0.25, and the average hours of the person's reworks, 31 over 7:
    not the rate of these, 1 of 7."""
    question = "재작업률과 재작업의 평균 시간, 전체 건수는?"
    view = world(RATE, terms=of_term(LONG))
    assert told(view, asked, question) == NAME
    again = spec(ref(RATE, "재작업률"), OF_REWORK | SAID)
    found, readings = answered(view, question, asked, again)
    assert ([float(x) for x in found.rows[0][:2]], readings) == ([0.25, pytest.approx(31 / 7)], 2)
    # Where the calculation counts some rows of it, that is its own.
    if "재작업의 평균 시간" in [m.label for m in asked.measures]:
        [row] = told(world(RATE, terms=of_term(WIDER)), asked, question)
        assert row[:2] == (0.25, 1.5)


def test_said_of_a_figure_beside_what_is_counted_so_is_of_the_term_too():
    """Of the repairs done, 2 of 6 are reworks, and 17 hours over the 6."""
    rate = definition("a4", "수리 재작업률", count("재작업", REWORK), count("전체 수리"))
    view = world(rate, terms=of_term(DONE, name="수리"))
    average, said = AVERAGE | {"label": "수리의 평균 시간"}, {"used_terms": ["수리"]}
    for asked in (spec(ref(rate), average, **said), spec(ref(rate, **said), average | said)):
        [row] = told(view, asked, "수리 재작업률과 수리의 평균 시간은?")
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
    for own, answer in ((LONG, NAME), (REWORK, 0.25)):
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
    assert figure(view, spec(ref(RATE), **SAID), "재작업만 보면?") == NAME


@pytest.mark.parametrize(
    "question", ["라인별 재작업 비중은?", "재작업이 몇 퍼센트인지 라인별로 보여줘"]
)
def test_asked_after_it_by_other_words_what_it_counts_by_is_its_own(question):
    """The document's reworks are some of the person's: of each line's repairs the document's
    rate (0.4 and 0), as where its name is said, and what the term says of a figure beside."""
    view = world(RATE, terms=of_term(WIDER))
    for asked in (spec(ref(RATE), **SAID), spec(ref(RATE, **SAID))):
        by_line = asked.model_copy(
            update={"dimensions": spec(count("n"), dimensions=LINES).dimensions}
        )
        assert [row[:2] for row in told(view, by_line, question)] == [("L1", 0.4), ("L2", 0.0)]
    [row] = told(view, spec(ref(RATE), count("재작업 건수"), **SAID), question)
    assert row[:2] == (0.25, 2)
    assert told(view, spec(ref(RATE), count("건수"), **SAID), question) == BESIDE


def test_a_term_is_the_definitions_own_by_where_the_question_says_it():
    """2 less 8, where the term is said in the name alone, or beside it of a figure that is of
    it, or the question says it and no name. Of the rows it would be 2 less 2: it is asked,
    where they are said to be, and where the question says no such thing."""
    less = definition("b3", "재작업 차이", count("a", REWORK), count("b"), op="difference")
    # A name that no text is of says nothing.
    view = world(less, terms=[concept("재작업", REWORK, synonyms=["(%)"])])
    beside = [hours("재작업 시간"), AVERAGE]
    for question, others, answer in (
        ("재작업 차이는?", [], -6),
        ("재작업 건의 재작업 차이는?", [], UNSETTLED),
        ("재작업 차이와 재작업 건의 시간과 평균 시간은?", beside, -6),
        ("재작업 건의 재작업 차이와 평균 시간은?", beside[1:], UNSETTLED),
        ("재작업이 얼마나 다른지?", [], -6),
        ("그 값은?", [], UNSETTLED),
    ):
        found = told(view, spec(ref(less, **SAID), *others), question)
        assert (found if answer == UNSETTLED else found[0][0]) == answer, question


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
        # Nor is another definition: of the 2 reworks 1 is of a tyre.
        asked = spec(ref(RATE), ref(TYRES, "y", **own), **SAID)
        [row] = told(world(RATE, TYRES), asked, "재작업률과 타이어비중은?")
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


def test_another_definition_beside_is_a_figure_beside():
    """4 of 8 are of tyres, 1 of the 2 reworks; 32 hours of 8 repairs, 3 of the 2 reworks."""
    view = world(RATE, TYRES, PER_DONE)
    question = "재작업률과 타이어비중은?"
    assert told(view, spec(ref(RATE), ref(TYRES, "타이어비중"), **SAID), question) == BESIDE
    [row] = told(view, spec(ref(RATE), ref(TYRES, "재작업 중 타이어비중"), **SAID), question)
    assert row[:2] == (0.25, 0.5)
    # Its own name says the term, and its calculation does not hold it: the hours of a rework
    # where it calls what it counts so, else it is asked.
    asked, question = (
        spec(ref(RATE), ref(PER_REPAIR, "y"), **SAID),
        "재작업률과 재작업 건당 시간은?",
    )
    for label, answer in (("n", NAME), ("재작업 건수", (0.25, 1.5))):
        per = definition("67", "재작업 건당 시간", hours("h"), count(label))
        found = told(world(RATE, per), asked, question)
        assert (found if answer == NAME else found[0][:2]) == answer
    # Asked by no name, whether it is said of the rows of the second is not known.
    assert told(world(RATE, per), asked, "재작업만 보면?") == BESIDE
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
