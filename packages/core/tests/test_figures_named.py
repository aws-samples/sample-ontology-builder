"""A definition read as rows, held to what the others its words name were read to, whatever
document says each (knowledge/figures_named.py, at a question: document_definitions.
still_held). Synthetic tables and wording, in three languages."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, snapshot, table

from core.knowledge.document_definitions import (
    DocumentDefinition,
    for_questions,
    scoped,
    still_held,
)
from core.knowledge.figures_named import built_on
from core.knowledge.model import (
    Concept,
    ConceptBinding,
    KnowledgeSnapshot,
    MetricKnowledge,
    TextForm,
)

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


def spend(word="Spend", said="Spend is the price of a night times the nights."):
    return told(word, said, formula=f"{word} = price * nights", read_as_words=True)


def called(name, *, column="points"):
    """KNOWN, its column called so."""
    tables = [
        t.model_copy(
            update={
                "columns": [
                    c.model_copy(update={"label": name}) if c.name == column else c
                    for c in t.columns
                ]
            }
        )
        for t in KNOWN.tables
    ]
    return KNOWN.model_copy(update={"tables": tables})


@pytest.mark.parametrize(
    ("word", "column", "key"),
    [
        ("Spend", "Yearly spend", "A key guest is one of a yearly spend of 100 or more."),
        ("Spend", "Yearly spend (KRW)", "A key guest is one of a yearly spend of 100 or more."),
        ("이용액", "연간 이용액", "우수 고객은 연간 이용액이 100 이상인 고객이다."),
        ("이용액", "연간이용액", "우수 고객은 연간 이용액이 100 이상인 고객이다."),
        ("利用額", "年間利用額", "優良客とは、年間利用額が100以上の客である。"),
    ],
)
def test_a_name_said_only_inside_a_columns_own_longer_one_is_the_columns(word, column, key):
    """ "Yearly spend" is a column's name: what another document computes "spend" of says
    nothing of it."""
    guest = told("Key guest", key, counted(of("points", "100", ">=")), document="policy")
    held = [spend(word), guest]
    assert built_on(called(column), held) == {}
    [now] = [d for d in for_questions(called(column), held) if d.word == "Key guest"]
    assert now.usable
    # Said by itself too, it is the other's figure.
    both = guest.model_copy(update={"meaning": f"{key} {word}: 200."})
    assert built_on(called(column), [spend(word), both]) == {1: [word]}
    # A column of another name holds no such word, for all the code can tell.
    assert built_on(called("Turnover"), held) == {1: [word]}


def in_part(word, meaning, what, *, column=None):
    """A word read as every row of the stays, a condition of its words left out."""
    unsaid = {"words": what, "what": "condition", "of": ""}
    read = {
        "mapped": False,
        "table": STAYS,
        "aggregation": "count_distinct" if column else "count",
        "column": column,
        "left_out": [unsaid],
    }
    return told(word, meaning, partial=read, read_as_words=True)


def of_stays(**names):
    """KNOWN with its table of stays called so (label, i18n)."""
    first, *others = KNOWN.tables
    return KNOWN.model_copy(update={"tables": [first.model_copy(update=names), *others]})


def form(label):
    return TextForm(label=label, origin="generated", basis="-")


@pytest.mark.parametrize(
    ("word", "said", "what", "long", "known"),
    [
        (
            "Stay",
            "A stay is a room taken for some nights, by phone or online.",
            "by phone or online",
            "A long one is a stay of 14 nights or more.",
            of_stays(label="Stays"),
        ),
        (
            "숙박",
            "숙박은 전화나 인터넷으로 방을 잡아 묵는 일이다.",
            "전화나 인터넷으로",
            "장기 건은 14박 이상인 숙박을 말한다.",
            of_stays(label="숙박"),
        ),
        # What the catalog calls it in another of its languages.
        (
            "宿泊",
            "宿泊とは、電話かネットで部屋を取って泊まることをいう。",
            "電話かネットで",
            "長期とは、14泊以上の宿泊をいう。",
            of_stays(label="숙박", i18n={"ja": form("宿泊")}),
        ),
    ],
)
def test_a_class_of_what_the_data_calls_its_rows_is_built_on_no_missing_figure(
    word, said, what, long, known
):
    """ "Stay: a room taken by phone or online" has no column for how it was taken, and is
    the rows' own name all the same: every class of stays is said by it."""
    stay = in_part(word, said, what)
    own = told("Long one", long, counted(of("nights", "14", ">=")))
    assert built_on(known, [stay, own]) == {}
    # A class of those rows that no column says is read as every one of them too: what is
    # built on it is another's.
    late = in_part("Late", "Late is after the promised hour.", "after the promised hour")
    poor = told("Poor stay", "A poor one is a late one.", counted(of("nights", "14", ">=")))
    assert built_on(known, [late, poor]) == {1: ["Late"]}


@pytest.mark.parametrize("by", ["key", "counted", "concept", "metric"])
def test_what_the_data_calls_its_rows_is_told_by_any_name_of_them(by):
    stay = in_part(
        "Visit",
        "A visit is made by phone or online.",
        "by phone or online",
        column="guest_id" if by == "counted" else None,
    )
    own = told("Long one", "A visit of 14 nights or more.", counted(of("nights", "14", ">=")))
    assert built_on(KNOWN, [stay, own]) == {1: ["Visit"]}
    more: dict = {}
    if by in ("key", "counted"):
        column = "stay_id" if by == "key" else "guest_id"
        more = {"tables": called("Visit number", column=column).tables}
    elif by == "concept":
        binding = ConceptBinding(table=STAYS, columns=["stay_id"], identity=True)
        more = {"concepts": [Concept(name="visit", label="Visit", bindings=[binding])]}
    else:
        counts = MetricKnowledge(
            id=f"{STAYS}.visits",
            name="visits",
            label="Visits",
            table=STAYS,
            aggregation="count",
            target_column=None,
            time_column=None,
        )
        more = {"metrics": [counts]}
    assert built_on(KNOWN.model_copy(update=more), [stay, own]) == {}


# A rule's class.
def ruled(assigned, text, *conditions):
    """What a rule says of the class it puts the stays of its conditions in, read whole."""
    return told(assigned, text, counted(*conditions, assigns=assigned))


@pytest.mark.parametrize(
    ("word", "said", "assigned", "more"),
    [
        (
            "Long stay",
            "A stay is long by its season: from 14 nights in winter, 21 in summer.",
            "Guest of a long stay",
            "One of over 100 points counts as a guest of a long stay.",
        ),
        (
            "장기 투숙",
            "장기 투숙은 겨울에는 14박, 여름에는 21박부터이다.",
            "장기 투숙 손님",
            "100점이 넘으면 장기 투숙 손님으로 본다.",
        ),
        (
            "長期滞在",
            "長期滞在は、冬は14泊、夏は21泊からとする。",
            "長期滞在の客",
            "100点を超える客は長期滞在の客とみなす。",
        ),
    ],
)
def test_what_a_rule_counts_in_a_class_as_well_is_not_what_the_class_is(word, said, assigned, more):
    """2026-12-24: such a rule, read whole, was what its class is, and the rows the same page
    puts there by a limit no column says were not of it."""
    by_season, rule = in_part(word, said, said), ruled(assigned, more, of("points", "100"))
    for held in ([by_season, rule], [rule, by_season]):
        assert built_on(KNOWN, held) == {held.index(rule): [word]}
        [now] = [d for d in for_questions(KNOWN, held) if d.word == assigned]
        assert now.structure is None and now.read_as_words and now.meaning == more
    # Nothing leaves the class open: it is what its rule says.
    assert built_on(KNOWN, [rule]) == {}
    # Another rule puts stays in the class of that very name, by what no column says. As it is
    # registered: none of no name but the class it assigns is held after.
    unsaid = [{"words": said, "what": "condition", "of": ""}]
    by_more = {"mapped": False, "table": STAYS, "aggregation": "count", "left_out": unsaid}
    another = told("", said, partial=by_more | {"assigns": assigned})
    assert built_on(KNOWN, [another, rule]) == {1: [assigned]}


def test_a_class_a_rule_tells_by_itself_is_what_the_rule_says():
    very = ruled("Very long stay", "From 30 nights a stay is very long.", of("nights", "30", ">="))
    # Its shorter name is of a class read whole, or of all the rows there are.
    long = told("Long stay", "A stay of 14 nights.", counted(of("nights", "14", ">=")))
    assert built_on(KNOWN, [long, very]) == {}
    stay = in_part("Stay", "A stay is a room taken by phone or online.", "by phone or online")
    assert built_on(of_stays(label="Stays"), [stay, very]) == {}
    # It is no class of the stays: what a guest is, or when one came.
    of_guests = in_part("Long stay", "Guests of a long stay come by habit.", "by habit")
    of_guests.partial["table"] = GUESTS
    came = in_part("Long stay", "A long stay is till the first knock.", "the first knock")
    came.partial.update(table=None, aggregation=None)
    for other in (of_guests, came):
        assert built_on(KNOWN, [other, very]) == {}
    # Read to codes the documents name, it is of the codes.
    codes = [
        {"table": STAYS, "column": "rhythm", "value": v, "label": v} for v in ("Weekly", "Rarely")
    ]
    listed = told("Rhythm", "Weekly or Rarely.", {"mapped": True, "code_labels": codes})
    open_ = in_part("Regular", "A regular is a guest we know.", "we know")
    of_code = ruled(
        "Loyal regular", "Guests of every week are loyal regulars.", of("rhythm", "Weekly", "=")
    )
    assert built_on(KNOWN, [listed, open_, of_code]) == {}
    assert built_on(KNOWN, [open_, of_code]) == {1: ["Regular"]}


def test_a_document_one_may_not_read_changes_nothing_of_what_they_are_given():
    guest = told(
        "Key guest",
        "A key guest is one of a spend of 100 or more.",
        counted(of("points", "100", ">=")),
        document="policy",
    )
    known: KnowledgeSnapshot = called("Turnover")
    _, alone = scoped(known, [guest], lambda _: True)
    assert [(d.word, d.usable) for d in alone] == [("Key guest", True)]
    _, theirs = scoped(known, [spend(), guest], lambda document: document != "guide")
    assert theirs == alone
    # Who reads both is told the figure is the other's.
    _, both = scoped(known, [spend(), guest], lambda _: True)
    assert all(not d.usable for d in both)
