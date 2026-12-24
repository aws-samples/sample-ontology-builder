"""A definition read as rows, held to what the others its words name were read to, whatever
document says each (knowledge/figures_named.py, at a question: document_definitions.
still_held). Synthetic tables and wording, in three languages."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, snapshot, table

from core.knowledge.document_definitions import DocumentDefinition, for_questions, still_held
from core.knowledge.figures_named import built_on
from core.knowledge.model import MetricKnowledge

STAYS, GUESTS = "stay.stays", "stay.guests"
KNOWN = snapshot(
    [
        table(
            STAYS,
            [
                column("stay_id", "string", "identifier"),
                column("guest_id", "string", "identifier"),
                column("nights", "bigint", "measure", label="Nights"),
                column("points", "double", "measure", label="Points of the stay"),
                column("rhythm", "string", "code", values=["Weekly", "Rarely"]),
            ],
            grain_columns=["stay_id"],
        ).model_copy(update={"key_columns": ["stay_id"]}),
        table(GUESTS, [column("guest_id", "string", "identifier")]),
    ]
)


def told(word, meaning, structure=None, *, document="guide", formula="", **more):
    return DocumentDefinition(
        word=word,
        meaning=meaning,
        document_id=document,
        document_name=f"{document}.pdf",
        citations=[f"document:{document}#analysis-1/segment-1"],
        structure=structure,
        usable=bool(structure),
        formula=formula,
        **more,
    )


def of(name, value, op=">"):
    return {"table": STAYS, "column": name, "op": op, "value": value}


def counted(*conditions, **more):
    return {
        "mapped": True,
        "table": STAYS,
        "aggregation": "count",
        "conditions": list(conditions),
        **more,
    }


def figure(aggregation, name):
    return {"mapped": True, "table": STAYS, "aggregation": aggregation, "column": name}


def score(word="Bond Score (BS)", meaning="It weighs points and nights.", **more):
    formula = "BS = 0.3 \\times points + 0.7 \\times nights"
    return told(word, meaning, formula=formula, read_as_words=True, **more)


@pytest.mark.parametrize(
    ("word", "said"),
    [
        ("Bond Score (BS)", "A guest whose BS is over 0.7."),
        ("Bond Score (BS)", "Guests of a high bond score."),
        ("유대 점수", "유대 점수가 0.7을 넘는 손님"),
        ("絆スコア", "絆スコアが0.7を超える宿泊客"),
    ],
)
@pytest.mark.parametrize("first", [True, False])
def test_a_limit_on_what_another_document_computes_is_no_limit_on_a_column(word, said, first):
    loyal = told("Loyal guest", said, counted(of("points", "0.7")), document="notes")
    held = [score(word), loyal] if first else [loyal, score(word)]
    for read in (still_held, for_questions):
        [now] = [d for d in read(KNOWN, held) if d.word == "Loyal guest"]
        # The question reads the document's words, no longer the rows of one column.
        assert now.structure is None and now.read_as_words and not now.usable
    # Alone, nothing says what the name is: read as it was.
    [now] = still_held(KNOWN, [loyal])
    assert now == loyal


def test_one_held_against_a_metric_is_pending_where_it_is_built_on_another_figure():
    guests = MetricKnowledge(
        id=f"{STAYS}.loyal",
        name="loyal",
        label="Loyal guest",
        table=STAYS,
        aggregation="count",
        target_column=None,
        filters=[],
        time_column=None,
    )
    known = KNOWN.model_copy(update={"metrics": [guests]})
    said = told(
        "Loyal guest",
        "A guest whose BS is over 0.7.",
        counted(of("points", "0.7")),
        metrics=[guests.id],
    )
    [now] = [d for d in still_held(known, [score(), said]) if d.word == "Loyal guest"]
    assert (now.metrics, now.pending, now.structure) == ([], [guests.id], None)


@pytest.mark.parametrize(
    ("made", "op", "counts", "stands"),
    [
        # An average over 50 is no row over 50.
        ("avg", ">", {}, False),
        # The largest is over a line where one row is, and under it only where all are.
        ("max", ">", {"aggregation": "count_distinct", "column": "guest_id"}, True),
        ("max", "<", {"aggregation": "count_distinct", "column": "guest_id"}, False),
        ("min", "<=", {}, True),
        ("min", ">", {}, False),
        # A stay's own points are the sum of its points; a guest's are not one stay's.
        ("sum", ">", {}, True),
        ("sum", ">", {"aggregation": "count_distinct", "column": "stay_id"}, True),
        ("sum", ">", {"aggregation": "count_distinct", "column": "guest_id"}, False),
    ],
)
def test_a_limit_on_a_figure_over_many_rows_is_one_on_each_only_where_it_says_the_same(
    made, op, counts, stands
):
    level = told("Guest level", "How far a guest is.", figure(made, "points"))
    high = told("High guest", "A guest level past 50.", counted(of("points", "50", op), **counts))
    assert bool(built_on(KNOWN, [level, high])) is not stands
    # A limit on another column is not one on the figure's.
    nights = told("High guest", "A guest level past 50.", counted(of("nights", "50", op)))
    assert built_on(KNOWN, [level, nights]) == {}


def test_a_name_the_catalog_calls_the_column_is_the_columns():
    own = told("Nights", "The nights stayed.", figure("avg", "nights"))
    long = told("Long stay", "Nights over 14.", counted(of("nights", "14")))
    assert built_on(KNOWN, [own, long]) == {}


def test_a_value_is_its_rows_whatever_its_words_say_those_are_like():
    weekly = counted(of("rhythm", "Weekly", "="))
    said = "Comes each week, usually with a BS over 0.7."
    assert built_on(KNOWN, [score(), told("Rhythm: Weekly", said, weekly)]) == {}
    # Another word's rows are told by all it says.
    assert built_on(KNOWN, [score(), told("Regular guest", said, weekly)]) == {
        1: ["Bond Score (BS)"]
    }


def test_a_name_inside_the_words_own_is_said_only_where_it_stands_alone():
    regular = told(
        "Regular",
        "A guest of five stays or three nights.",
        read_as_words=True,
        partial={"mapped": False, "joined": "any"},
    )
    long = counted(of("nights", "14"))
    own = told("Quiet regular", "A quiet regular stays over 14 nights.", long)
    assert built_on(KNOWN, [regular, own]) == {}
    other = told("Quiet regular", "A quiet regular is a regular staying over 14 nights.", long)
    assert built_on(KNOWN, [regular, other]) == {1: ["Regular"]}


def test_what_a_reading_left_out_is_no_part_of_what_a_question_reads():
    partial = {"mapped": False, "table": STAYS, "conditions": [of("points", "0.7")]}
    held = told("Loyal guest", "A loyal one.", read_as_words=True, partial=partial)
    assert still_held(KNOWN, [held])[0].partial == partial
    assert for_questions(KNOWN, [held])[0].partial is None


def test_codes_the_documents_name_are_no_column_a_name_was_put_near():
    """ "Regulars come every week, unlike the lapsed" is of a code the document calls so,
    whatever else its words name; beside a limit on a number, it may be read near a name."""
    label = {"table": STAYS, "column": "rhythm", "value": "Weekly", "label": "every week"}
    codes = told("Rhythm", "Weekly is every week.", {"mapped": True, "code_labels": [label]})
    unsaid = {"words": "came once", "what": "condition", "of": ""}
    lapsed = told(
        "Lapsed", "A guest who came once.", partial={"mapped": False, "left_out": [unsaid]}
    )
    weekly = of("rhythm", "Weekly", "=")
    regular = told("Regular", "Every week, so not lapsed.", counted(weekly))
    assert built_on(KNOWN, [codes, lapsed, regular]) == {}
    assert built_on(KNOWN, [lapsed, regular]) == {1: ["Lapsed"]}
    keen = told("Keen", "Every week, not lapsed.", counted(weekly, of("points", "3")))
    assert built_on(KNOWN, [codes, lapsed, keen]) == {2: ["Lapsed"]}
    # A number the documents make of parts is no code, however near one is.
    bonded = told("Bonded", "A guest whose BS is over 0.7.", counted(weekly))
    assert built_on(KNOWN, [codes, score(), bonded]) == {2: ["Bond Score (BS)"]}
