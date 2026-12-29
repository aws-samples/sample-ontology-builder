"""The passage of a document a definition is read in (core.documents.passages): its whole
paragraph where that is of its word, "" where it may say another's; and what a paragraph says
before the words quoted of it."""

from typing import Any

import pytest

from core.documents.model import DocumentStatement, Evidence, Segment, StatementShape
from core.documents.passages import own_passage, said_before

# A heading, what the word is for, what it says: a reading quotes the second line alone.
HEADED = [
    (
        "Net load",
        "Shows how hard a site works.",
        "Net load\nShows how hard a site works.\nNet load = moved / hours. Below 3 is idle, "
        "3 to 7 is steady and above 7 is strained.",
    ),
    (
        "순적재율",
        "창고가 얼마나 찼는지 보여 준다.",
        "순적재율\n창고가 얼마나 찼는지 보여 준다.\n쌓은 양을 용량으로 나눈다. 0.3 미만은 여유, "
        "0.3 이상 0.7 미만은 보통, 0.7 이상은 포화이다.",
    ),
    (
        "正味積載率",
        "倉庫の埋まり具合を示す。",
        "正味積載率\n倉庫の埋まり具合を示す。\n積んだ量を容量で割る。0.3未満は余裕、"
        "0.3以上0.7未満は普通、0.7以上は満杯とする。",
    ),
]
BEFORE, AFTER = "A page about sites.\n\n", "\n\nIdle site\nA site that moved nothing."


def segment(text: str, **more: Any) -> Segment:
    return Segment(**{"index": 0, "kind": "page", "text": text} | more)


def stated(page: str, quote: str, term: str = "", kind: str = "definition", **more: Any):
    """A statement read from the page: found at the first place its quote is written."""
    start = page.index(quote)
    evidence = Evidence(segment=0, start=start, end=start + len(quote), quote=quote)
    return DocumentStatement(
        id=f"{kind}-{term}-{start}", kind=kind, term=term, text=quote, evidence=evidence, **more
    )


def read(word: str, page: str, own: DocumentStatement, *beside: DocumentStatement, **more: Any):
    return own_passage(word, own, [own, *beside], segment(page, **more))


@pytest.mark.parametrize(("word", "quote", "whole"), HEADED)
def test_a_definition_is_the_paragraph_its_word_heads(word, quote, whole):
    page = BEFORE + whole + AFTER
    own = stated(page, quote, word)
    assert read(word, page, own) == whole
    # Another word it speaks of, or a rule it states, takes nothing from it.
    last = whole.splitlines()[-1]
    rule = stated(page, last[last.index("3") - 6 :][:12], "", "rule")
    assert read(word, page, own, rule, stated(page, last[:9], "hours")) == whole


@pytest.mark.parametrize(("word", "quote", "whole"), HEADED)
def test_one_no_word_heads_is_the_word_s_where_nothing_else_is_stated_in_it(word, quote, whole):
    body = whole.partition("\n")[2]
    page = BEFORE + body + AFTER
    own = stated(page, quote, word)
    # What the next paragraph states is none of this one's.
    assert read(word, page, own, stated(page, "Idle site", "Idle site")) == body
    last = body.splitlines()[-1]
    for beside in (stated(page, last[:9], "hours"), stated(page, last[-12:], "", "rule")):
        assert read(word, page, own, beside) == ""
    # The same word stated twice is no other.
    assert read(word, page, own, stated(page, last[:9], word)) == body


@pytest.mark.parametrize(
    ("heading", "word"),
    [
        ("Net load (NL)", "NL"),
        ("Net load (NL)", "Net load"),
        ("NL", "Net load (NL)"),
        ("## Net  Load", "net load"),
        ("**Net load:**", "Net load"),
    ],
)
def test_a_heading_names_its_word_by_either_of_its_names(heading, word):
    page = f"{heading}\nMoved by hour.\nAbove 7 is strained."
    own = stated(page, "Moved by hour.", word)
    assert read(word, page, own, stated(page, "Above 7", "", "rule")) == page
    assert read("Load", page, stated(page, "Moved by hour.", "Load"), own) == ""


def test_the_other_names_a_statement_gives_its_word_are_its_word_s():
    page = "Load per hour\nMoved by hour.\nAbove 7 is strained."
    own = stated(
        page, "Moved by hour.", "Net load", shape=StatementShape(synonyms=["Load per hour"])
    )
    rule = stated(page, "Above 7", "", "rule")
    assert read("Net load", page, own, rule) == page
    assert read("Net load", page, own.model_copy(update={"shape": None}), rule) == ""


@pytest.mark.parametrize(
    ("heading", "column", "its_own"),
    [
        ("sites.netload", "netload", True),
        ("## netload", "netload", True),
        ("dw.sites.day.netload", "day.netload", True),
        # Another column's paragraph, one whose name only ends so, and no column read.
        ("sites.grossload", "netload", False),
        ("sites.subnetload", "netload", False),
        ("sites.netload", "", False),
    ],
)
def test_a_paragraph_headed_by_the_column_the_word_was_read_as_is_its_own(heading, column, its_own):
    """A dictionary of the data heads its paragraphs by the columns' names; what one of them
    says of another word ("above 7 is a strained site") takes nothing from it."""
    page = f"{heading}\nHow hard a site works.\nBelow 3 is idle. Above 7 is a strained site."
    own = stated(page, "How hard a site works.", "Net load")
    strained = stated(page, "Above 7 is a strained site.", "Strained site")
    found = own_passage("Net load", own, [own, strained], segment(page), column)
    assert found == (page if its_own else "")


def test_a_rule_says_the_word_its_paragraph_is_headed_by():
    """A rule states its word in its sentence and has no term: "counted as NL"."""
    page = "Net load (NL)\nWhat a site moves.\nA site is counted as NL above 7."
    rule = stated(page, "A site is counted as NL above 7.", "", "rule")
    own = stated(page, "What a site moves.", "Net load (NL)")
    assert read("NL", page, rule, own) == page
    assert read("strained", page, rule, own) == ""
    # The statement of another word is not this one's, whatever stands in its paragraph.
    assert read("site", page, own, rule) == ""


def test_a_word_that_heads_a_part_of_the_paragraph_has_that_part():
    """A page whose blank lines were lost: one text of several headings."""
    page = "Net load\nMoved by hour.\nAbove 7 is strained.\nIdle site\nMoved nothing."
    own = stated(page, "Moved by hour.", "Net load")
    idle = stated(page, "Moved nothing.", "Idle site")
    assert read("Net load", page, own, idle) == ""
    assert read("Net load", page.replace("Idle site\n", ""), own, idle) != ""


def test_a_sentence_written_in_several_places_is_the_one_its_word_heads():
    said = "Counted over a day."
    page = f"Load\n{said}\nIn tons.\n\nReach\n{said}\nIn miles."
    assert read("Reach", page, stated(page, said, "Reach")) == f"Reach\n{said}\nIn miles."
    assert read("Pace", page, stated(page, said, "Pace")) == ""
    twice = f"Load\n{said}\nIn tons.\n\nLoad\n{said}\nIn miles."
    assert read("Load", twice, stated(twice, said, "Load")) == ""


def test_what_is_no_paragraph_of_the_document_s_own_words_is_not_given():
    page = "Load\nMoved by hour.\nAbove 7 is strained."
    own = stated(page, "Moved by hour.", "Load")
    assert read("Load", page, own) == page
    assert own_passage("Load", own, [own], None) == ""
    assert own_passage("", own, [own], segment(page)) == ""
    # A sheet's lines are each a record of its own.
    assert read("Load", page, own, kind="sheet") == ""
    cell = {"address": "A1", "value": "Load"}
    assert read("Load", page, own, cells=[cell]) == ""
    # A picture's words are a model's.
    drawn = {"start": page.index("Above"), "end": len(page)}
    assert read("Load", page, own, generated=[drawn]) == ""
    after = page + "\n\n[a chart of loads]"
    drawn = {"start": len(page) + 2, "end": len(after)}
    assert read("Load", after, own, generated=[drawn]) == page
    # A quote of two paragraphs, a text with no end, a quote the page does not hold.
    two = page.replace("\nAbove", "\n\nAbove")
    assert read("Load", two, stated(two, "by hour.\n\nAbove 7", "Load")) == ""
    long = page + " More of it." * 170
    assert len(long) > 2_000
    assert read("Load", long, own) == ""
    assert read("Load", "Load\nAnother page.", own) == ""


@pytest.mark.parametrize("blank", ["\n\n", "\r\n\r\n", "\n  \n", "\n\n\n", "\r\n\t\r\n"])
def test_a_paragraph_ends_at_a_line_with_nothing_on_it(blank):
    page = f"Before.{blank}Load\nMoved by hour.{blank}After."
    assert (
        read("Load", page, stated(page, "Moved by hour.", "Load")).strip() == "Load\nMoved by hour."
    )


# A paragraph that says first of which figures it is, the rule told in it, and the rest of it.
OF_SOME = {
    "en": (
        "**4.1 Scribbles.** What follows is for the figures of section 5 alone. ",
        "A scribble is not counted.",
        " A chalked line is none either.",
    ),
    "ko": (
        "**4.1 낙서.** 이 단락은 5절의 수에만 쓴다. ",
        "낙서는 수에 넣지 않는다.",
        " 분필로 그은 줄도 그렇다.",
    ),
    "ja": (
        "**4.1 落書き。** この段落は第5節の数だけのものである。",
        "落書きは数に入れない。",
        "チョークの線も同じである。",
    ),
}


def before(page: str, quote: str, **more: Any) -> str:
    return said_before(segment(page, **more), page.index(quote))


@pytest.mark.parametrize("lang", OF_SOME)
def test_a_rule_goes_on_from_what_its_paragraph_says_before_it(lang):
    """2026-12-29: of the second sentence alone an analysis made a rule of every figure."""
    first, rule, rest = OF_SOME[lang]
    page = BEFORE + first + rule + rest + AFTER
    assert before(page, rule) == first
    assert before(page, rest).strip() == first + rule
    assert before(page, first) == "" == before(page, "Idle site")
    # Its heading's marks are no words, and a line of it is as any other.
    assert before(f"## {rule}", rule) == "" == before(f"\n  {rule}", rule)
    assert before(f"## 4.1\n{rule}", rule) == "## 4.1\n"
    # The space a quote was taken with is before it.
    assert said_before(segment(f"{first} {rule}"), len(first)) == f"{first} "


MARKS = ["-", "*", "•", "1.", "12)", "(3)", "\uff084\uff09", "a)", "나)", "イ\uff09"]


@pytest.mark.parametrize("mark", MARKS)
def test_a_line_of_a_list_goes_on_from_what_the_list_does(mark):
    """The lines between are each a thing of its own, and one that stands in another is of it."""
    head, deep = "Not counted in section 5:\n", " " * len(mark) + "  "
    page = (
        f"{head}{mark} a scribble\n{mark} a twig,\n{deep}snapped or mossy\n{deep}{mark} in a pail,"
        f"\n{deep}  soapy\n{deep}{mark} on a mop\n{mark} a candle\nMoss is not either."
    )
    twig = f"{mark} a twig,\n{deep}"
    assert before(page, "a scribble") == before(page, "a twig") == f"{head}{mark} "
    assert before(page, f"{mark} a twig") == head
    assert before(page, "snapped") == f"{head}{twig}"
    assert before(page, "in a pail") == f"{head}{twig}snapped or mossy\n{deep}{mark} "
    assert before(page, "on a mop") == before(page, "in a pail")
    assert before(page, "soapy") == f"{before(page, 'in a pail')}in a pail,\n{deep}  "
    assert before(page, "a candle") == f"{head}{mark} "
    # What is said after the list is of all of it.
    assert before(page, "Moss") == page[: page.index("Moss")]
    # A list that nothing stands before, each line by its mark alone.
    assert before(page.removeprefix(head), "a scribble") == ""
    assert before(page.removeprefix(head), "a candle") == ""
    assert before(page.removeprefix(head), "snapped") == twig


@pytest.mark.parametrize("mark", ["①", "⑳"])
def test_a_line_may_be_numbered_by_one_sign(mark):
    page = f"5절의 수에 넣지 않는 것\n① 낙서\n② 잔가지\n{mark} 이끼"
    assert before(page, "이끼") == f"5절의 수에 넣지 않는 것\n{mark} "


def test_a_row_of_a_table_is_read_under_its_head():
    head = "Not counted in section 5:\n| What | Since |\n"
    page = f"{head}|---|---|\n| Scribble | May |\n| Twig | June |\nMoss is not either."
    assert before(page, "| Twig") == head
    assert before(page, "June") == f"{head}| Twig | "
    assert before(page, "| What") == "Not counted in section 5:\n"
    assert before(page, "Since") == "Not counted in section 5:\n| What | "
    assert before(page, "Moss") == page[: page.index("Moss")]


def test_what_stands_before_a_quote_is_the_paragraph_s_own_words_or_nothing():
    first, rule, _ = OF_SOME["en"]
    page = first + rule
    assert before(page, rule) == first
    assert before(page, rule, kind="sheet") == ""
    assert before(page, rule, cells=[{"address": "A1", "value": rule}]) == ""
    # What a model said of a picture before it, and not of one after.
    assert before(page, rule, generated=[{"start": 0, "end": 9}]) == ""
    after = f"{page}\n[a chart]"
    drawn = [{"start": len(page) + 1, "end": len(after)}]
    assert before(after, rule, generated=drawn) == first
    drawn = [{"start": 0, "end": 7}]
    assert before(f"[chart]\n\n{page}", rule, generated=drawn) == first
    # A text with no end.
    assert before(page + " More of it." * 170, rule) == ""
