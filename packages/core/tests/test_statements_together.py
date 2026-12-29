"""What a document says of one word in several places, read as the one definition it is: every
statement of it is answered for, two against each other are its owner's to settle, and the
calculation is used while they are the ones it was read of. A hotel's stays; the models are
fakes."""

import json

import pytest
from figure_sql import as_written, held_to_words
from test_calculation_reading import Writes, col, op
from test_calculation_rules import HOTEL, STAYS, definition, measures, over, quoted, uses, where
from test_query_semantics import snapshot

from core.documents.definition_rules import Rule
from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation, together
from core.knowledge.edit import TermAdd, apply_changes
from core.query import document_calculation as dc
from core.query.calculation_review import questions
from core.query.definition_choice import as_stated, document_terms, with_document_held
from core.query.held import HeldDefinition, held_in

WORD = "Stay price"
MEAN = "The stay price is the average price of a stay."
FEW = "A stay of fewer than 2 guests is left out of the stay price."
AT = "document:guide#analysis-1/segment-"
UNDER = {f"{AT}3": "3. Prices", f"{AT}9": ""}


def stated(
    n: int, *quotes: str, word: str = WORD, of: str = "guide", **extra
) -> DocumentDefinition:
    """A statement of the word in the document's segment `n`."""
    d = definition(word, *quotes, of=of, **extra)
    return d.model_copy(update={"citations": [f"document:{of}#analysis-1/segment-{n}"]})


def average(*filters: dict, **extra) -> dict:
    return measures(over("avg", "stay price", *filters, column="price"), **extra)


GUESTS = where(">=", "2", "guests")
RIGHT = average(GUESTS, stated=uses("computed", "computed"))


def held_to(d: DocumentDefinition, wrote: dict, *rules: Rule):
    return held_to_words(HOTEL, d, (), as_written(wrote), rules, UNDER)


def codes(found: ReadCalculation | list) -> list[str]:
    assert isinstance(found, list), found
    return [f.code for f in found]


# ---- every statement is answered for -------------------------------------------------


def test_a_word_said_in_two_places_is_held_only_where_both_are_answered_for():
    d = together([stated(3, MEAN), stated(9, FEW)])
    found = held_to(d, RIGHT)
    assert isinstance(found, ReadCalculation) and found.held is not None
    # The other statement is left out: unanswered, answered as of no effect, or said twice.
    alone = average(stated=uses("computed"))
    assert codes(held_to(d, alone)) == ["statement_unanswered", "number_unused"]
    assert codes(held_to(d, average(stated=uses("computed", "unchanged")))) == ["number_unused"]
    twice = [*uses("computed", "computed"), {"n": 2, "use": "unchanged"}]
    assert codes(held_to(d, average(GUESTS, stated=twice))) == ["statement_unanswered"]
    # One that changes the number and is not written leaves the definition its words.
    kept = held_to(d, average(stated=uses("computed", "unwritten")))
    assert isinstance(kept, ReadCalculation) and (kept.held, kept.why) == (None, "open")
    assert [lack.name for lack in kept.lacks] == [FEW]
    # Two others tell whether it is, where what is written counts by it all the same.
    marked = average(GUESTS, stated=uses("computed", "unwritten"))
    for *readings, why in ((marked, RIGHT, RIGHT, ""), (average(stated=marked["stated"]), "open")):
        model = Writes(*readings)
        found = dc.read(model, "m", HOTEL, d, [], "the catalog", (), UNDER)
        assert (found.why, len(model.asked), model.records) == (why, len(readings), [])


def test_a_statement_of_a_day_is_counted_from_that_day():
    from_may = "From 1 May 2026 a stay called off is counted in the stay price at 0."
    d = together([stated(3, MEAN), stated(9, from_may)])
    unchanged = {"quote": "at 0", "why": "note"}
    wrote = average(stated=uses("computed", "computed"), left_out=[unchanged])
    assert "rule_undated" in codes(held_to(d, wrote))


@pytest.mark.parametrize(
    ("mean", "few", "called_off"),
    [
        (MEAN, "Stays called off and those of under 2 guests are not in it.", "called off"),
        ("단가는 숙박 한 건의 평균 요금이다.", "취소된 숙박과 손님 2명 미만은 뺀다.", "취소된"),
        ("単価は宿泊一件の平均料金である。", "取り消された宿泊と2人未満は除く。", "取り消された"),
    ],
)
def test_it_is_so_in_any_language(mean, few, called_off):
    d = together([stated(3, mean), stated(9, few)])
    on = {"codes": [quoted("X", called_off)], "stated": uses("computed", "computed")}
    found = held_to(d, average(where("!=", "X"), GUESTS, **on))
    assert isinstance(found, ReadCalculation) and found.held is not None
    # Its first sentence alone, or the second in part.
    first = codes(held_to(d, average(stated=uses("computed", "unchanged"))))
    assert first == ["number_unused"]
    assert codes(held_to(d, average(where("!=", "X"), **on))) == ["number_unused"]


def test_the_reader_is_given_each_statement_once_in_the_document_s_order_under_its_heading():
    again = stated(9, FEW, "Shown at the desk.")
    d = together([again, stated(3, MEAN), stated(9, FEW)])
    model = Writes(RIGHT, RIGHT)
    found = dc.read(model, "m", HOTEL, d, [], "the catalog", (), UNDER)
    assert found.held is not None and len(model.asked) == 2
    given = json.loads(model.asked[0][0]["content"][0]["text"])
    assert given["definition"] == [
        {"n": 1, "at": "3. Prices", "says": MEAN},
        {"n": 2, "says": f"{FEW}\nShown at the desk."},
    ]
    # Said in one place, or twice the same, it is one text.
    model = Writes(average(), average())
    once = together([stated(3, MEAN), stated(9, MEAN)])
    assert dc.read(model, "m", HOTEL, once, [], "the catalog", (), UNDER).held is not None
    given = json.loads(model.asked[0][0]["content"][0]["text"])
    assert given == {"word": WORD, "at": "3. Prices", "definition": MEAN, "others": []}


def test_what_is_said_in_several_places_stands_under_each_of_their_headings():
    """A rule of one part of the document alone is of what is said there, though it is said
    elsewhere too."""
    under = UNDER | {f"{AT}5": "5. The year", f"{AT}7": "7. Beds"}
    alone = stated(3, MEAN)
    twice = together([stated(5, MEAN), alone, stated(5, MEAN)])
    # The one of the fifth holds the first's words with those of the next.
    held = together([alone, stated(5, MEAN, FEW), stated(7, "It is told in euros.")])
    for d, at in (
        (alone, ["3. Prices"]),
        (twice, ["3. Prices; 5. The year"]),
        (held, ["3. Prices; 5. The year", "7. Beds"]),
        (stated(9, MEAN), [""]),
        (stated(4, MEAN), [""]),
    ):
        assert dc.headings_of(d, under) == at
        told = dc._given(d, [], [], under)
        shown = [told] if len(at) == 1 else told["definition"]
        assert [each.get("at", "") for each in shown] == at


def test_a_rule_is_given_with_the_heading_it_stands_under():
    rules = [Rule(FEW, at="8. Left out"), Rule("Stays are whole.")]
    told = dc._given(stated(3, MEAN), [], rules, UNDER)
    assert told["rules"] == [
        {"n": 1, "says": FEW, "at": "8. Left out"},
        {"n": 2, "says": "Stays are whole."},
    ]


def test_a_rule_is_given_from_where_its_paragraph_begins_and_a_reading_is_held_to_it_alone():
    """What stands before its words tells what they are of, and is no word of the rule: no number
    of that is said by it, nor the day from which on rows are counted so."""
    few, before = "A stay of few guests is left out of the stay price.", "Fewer than 2 are few. "
    rule, d = Rule(few, before=before), stated(3, MEAN)
    each = [rule, rule._replace(quote="Few: out."), rule._replace(before="")]
    shown = dc._given(d, [], each, {})["rules"]
    assert [r.get("quote") for r in shown] == [before + few, f"{before}Few: out.", None]
    wrote = average(GUESTS, stated=uses("computed"), rules=uses("computed"))
    assert codes(held_to(d, wrote, rule)) == ["number_invented"]
    assert isinstance(held_to(d, wrote, rule._replace(says=FEW)), ReadCalculation)
    since = rule._replace(before="It is so for every stay from 3 March 2031. ")
    day = {"quote": since.before.strip(), "day": "2031-03-03", "column": "day_in"}
    of_its_day = average(stated=uses("computed"), rules=uses("computed"), from_day=day)
    assert "misquoted" in codes(held_to(d, of_its_day, since))


@pytest.mark.parametrize(
    "before", ["Fewer than 2 are few. ", "2명 미만이면 적다. ", "2名に満たなければ少ない。"]
)
def test_a_clause_left_out_is_what_it_says_of_the_rules_and_not_what_only_leads_them(before):
    few = "A stay of few guests is left out of the stay price."
    rule, d = Rule(few, before=before), stated(3, MEAN)

    def leaves(quote: str, of: DocumentDefinition = d, *by: Rule):
        by = by or (rule,)
        clause = {"quote": quote, "why": "note"}
        use = uses(*["unchanged"] * len(by))
        wrote = average(stated=uses("computed"), rules=use, left_out=[clause])
        return held_to(of, wrote, *by)

    def left(quote: str, *by: Rule) -> list[str]:
        found = leaves(quote, d, *by)
        assert isinstance(found, ReadCalculation) and found.held, found
        return found.left_out

    # What leads the rule says nothing of it; copied with the rule's words, those are the clause.
    assert left(before.strip()) == []
    assert left(before + few) == left(few) == [few]
    assert left(before + few[:21]) == ["A stay of few guests"]
    assert left(f"{before}Few: out.", rule._replace(quote="Few: out.")) == ["Few: out."]
    # Of two in one paragraph, those of each; one of neither is of the paragraph alone.
    late = Rule("One of a late bell is too.", before=f"{before}{few} So much for them. ")
    assert left(before + few, rule, late) == [few]
    assert left(late.shown(), rule, late) == [few, late.says]
    assert left("So much for them.", rule, late) == []
    # One of nothing given is told back.
    assert codes(leaves("Fewer than 3 are few.")) == ["misquoted"]
    assert codes(leaves(before.strip(), d, rule._replace(before=""))) == ["misquoted"]
    # A number of the definition's own is not left out by what leads a rule.
    own = stated(3, f"{MEAN} 2 guests are asked to share.")
    assert "number_unused" in codes(leaves(before.strip(), own))
    # Its own words are its own where they lead a rule too, and so is what it is called.
    after_it = rule._replace(before=f"{MEAN} 2 guests are asked to share. ")
    assert "number_unused" not in codes(leaves("2 guests are asked to share.", own, after_it))
    named = stated(3, "The stay 7 is the average price of a stay.", word="Stay-7")
    called = rule._replace(before="Stay-7: ")
    assert isinstance(leaves("Stay-7", named, called), ReadCalculation)


# ---- two against each other ----------------------------------------------------------


def test_two_statements_against_each_other_are_its_owner_s_to_settle():
    three = "The stay price leaves out a stay of fewer than 3 guests."
    d = together([stated(3, MEAN + " " + FEW), stated(9, three)])
    against = {"n": 2, "use": "against", "of": 1, "asks": "From how many guests on?"}
    wrote = average(GUESTS, stated=[*uses("computed"), against])
    model = Writes(wrote)
    found = dc.read(model, "m", HOTEL, d, [], "the catalog", (), UNDER)
    assert (found.held, found.why, len(model.asked)) == (None, "statements_apart", 1)
    [asked] = questions(HOTEL, d.model_copy(update={"calculation": found}))
    shown = f"[3. Prices] \u201c{MEAN} {FEW}\u201d\n\u201c{three}\u201d"
    assert asked == {"kind": "missing", "ask": f"From how many guests on?\n{shown}"}
    # Against none of them, nothing is said of it.
    for of in (None, 2, 7):
        wrote = average(GUESTS, stated=[*uses("computed"), against | {"of": of}])
        assert "statement_unanswered" in codes(held_to(d, wrote))


def test_one_reading_that_finds_them_apart_is_enough():
    d = together([stated(3, MEAN), stated(9, FEW)])
    against = {"n": 2, "use": "against", "of": 1, "asks": "Is it left out?"}
    model = Writes(RIGHT, average(stated=[*uses("computed"), against]))
    found = dc.read(model, "m", HOTEL, d, [], "the catalog", (), UNDER)
    assert (found.held, found.why) == (None, "statements_apart")


# ---- what a question is given of it --------------------------------------------------


def as_one(*each: DocumentDefinition) -> list[DocumentDefinition]:
    """The statements with the calculation read of them all, as a registration keeps it."""
    found = held_to(together(each), RIGHT)
    assert isinstance(found, ReadCalculation) and found.held is not None
    return [d.model_copy(update={"calculation": found}) for d in each]


def told(question: str, *each: DocumentDefinition) -> list[HeldDefinition]:
    """The definitions a question's writer may refer to by id, of what documents say."""
    view = snapshot([STAYS])
    view._document_definitions = list(each)
    kept = apply_changes(view, [TermAdd(term=t) for t in document_terms(view, question)])
    kept._document_definitions = view._document_definitions
    return list(held_in(with_document_held(kept, question)).values())


def test_the_calculation_stands_while_the_document_says_of_the_word_what_it_said():
    mean, few = as_one(stated(3, MEAN), stated(9, FEW))
    for d in (mean, few):
        assert dc.as_read(HOTEL, d, [mean, few]) is not None
        assert dc.as_read(HOTEL, d, [few, mean]) is not None
    now = few.model_copy(update={"meaning": "A stay of fewer than 3 guests is left out."})
    more = stated(12, "A stay of the staff is left out of the stay price.")
    assert dc.as_read(HOTEL, mean, [mean, now]) is None
    assert dc.as_read(HOTEL, now, [mean, now]) is None
    assert dc.as_read(HOTEL, mean, [mean]) is None
    assert dc.as_read(HOTEL, mean, [mean, few, more]) is None
    # Nor does one read of a single statement, once there are two.
    found = held_to(mean, average())
    assert isinstance(found, ReadCalculation) and found.held is not None
    single = mean.model_copy(update={"calculation": found})
    assert dc.as_read(HOTEL, single, [single]) is not None
    assert dc.as_read(HOTEL, single, [single, few]) is None
    # Another document's statement of the word is none of these.
    theirs = stated(1, "The stay price is what a guest paid.", of="memo")
    assert dc.as_read(HOTEL, mean, [mean, few, theirs]) is not None


def test_a_word_is_one_however_it_is_cased_and_another_document_s_is_none_of_it():
    """A glossary's "stay price" is the chapter's "Stay price"; the memo's is the memo's."""
    lower = stated(9, FEW, word="stay price", read_as_words=True)
    both = as_one(stated(3, MEAN, read_as_words=True), lower)
    theirs = stated(1, "The stay price is told by the desk.", word="stay price", of="memo")
    for d in both:
        assert dc.as_read(HOTEL, d, [theirs, *both]) is not None
        assert dc.as_read(HOTEL, d, [theirs, d]) is None
    [held] = told("What is the stay price?", *both)
    assert held.id == dc.document_id("guide", WORD)
    # The memo's is no definition its words name: they are of the word itself.
    alone = held_to(together([stated(3, MEAN), lower]), RIGHT)
    assert dc.named_in(HOTEL, both[0], [theirs, *both]) == []
    assert isinstance(alone, ReadCalculation) and list(alone.written_with) == [held.id]


def test_a_question_is_given_one_definition_of_it_with_the_calculation_read_of_all():
    apart = [stated(3, MEAN, read_as_words=True), stated(9, FEW, read_as_words=True)]
    # Read of neither, which of two places is meant stays the question's to say.
    assert as_stated(apart) is None
    both = as_one(*apart)
    one = as_stated(both)
    assert one is not None and one.meaning == f"{MEAN} {FEW}"
    # Of one, or of other words, they are not one.
    assert as_stated([both[0], apart[1]]) is None
    assert as_stated([both[0], both[1].model_copy(update={"meaning": "Otherwise."})]) is None
    assert as_stated([*both, stated(1, MEAN, of="memo")]) is None
    [held] = told("What is the stay price?", *both)
    assert held.id == dc.document_id("guide", WORD)
    assert [f.value for f in held.measures[0].filters] == ["2"]


def test_a_statement_read_by_its_structure_is_one_of_them():
    """Three places, one of them a condition the catalog holds: a question is given that one
    apart, and the calculation read of all three all the same."""
    off = {"mapped": True, "table": "hotel.stays", "conditions": [where("=", "X")]}
    none = stated(12, "A stay called off has no stay price.", usable=True, structure=off)
    each = [stated(3, MEAN, read_as_words=True), stated(9, FEW, read_as_words=True), none]
    wrote = average(GUESTS, where("!=", "X"), codes=[quoted("X", "called off")])
    found = held_to(together(each), wrote | {"stated": uses(*["computed"] * 3)})
    assert isinstance(found, ReadCalculation) and found.held is not None, found
    kept = [d.model_copy(update={"calculation": found}) for d in each]
    assert as_stated(kept[:2]) is None
    assert as_stated(kept[:2], kept) is not None
    [held] = told("What is the stay price?", *kept)
    assert [f.column for f in held.measures[0].filters] == ["guests", "state"]
    # The one of a structure says something else now: the calculation is no longer theirs.
    now = none.model_copy(update={"meaning": "A stay called off counts half."})
    assert told("What is the stay price?", *kept[:2], now) == []


def test_a_formula_one_place_writes_is_not_the_calculation_of_all_of_them():
    """Code reads the formula and nothing of what the other place leaves out of it."""
    formula = "Net price = price - rebate"
    due = "The net price of a stay of fewer than 2 guests is 0."
    net = {"figure": op("-", col("price", "hotel.stays"), col("rebate", "hotel.stays"))}
    alone = stated(3, formula, word="Net price", formula=formula, read_as_words=True)
    alone.named = [("hotel.stays", "price"), ("hotel.stays", "rebate")]
    other = stated(9, due, word="Net price", read_as_words=True)
    few = {"when": where("<", "2", "guests"), "then": {"number": 0}}
    case = {"case": {"branches": [few], "otherwise": net["figure"]}}
    wrote = {"kind": "figure", "table": "hotel.stays", "figure": case}
    found = held_to(together([alone, other]), wrote | {"stated": uses("computed", "computed")})
    assert isinstance(found, ReadCalculation) and found.held is not None, found
    both = [d.model_copy(update={"calculation": found}) for d in (alone, other)]
    question = "What is the net price of each stay?"
    [read] = told(question, *both)
    assert read.figure is not None and read.figure.case is not None
    [by_code] = told(question, alone)
    assert by_code.figure is not None and by_code.figure.case is None


def test_a_written_formula_is_held_to_the_rows_no_other_words_tell_apart():
    """ "Price less rebate", and elsewhere what a stay called off pays, or one of no rebate:
    the formula is the figure of the other stays, read as it groups them."""
    formula = "Due = price - rebate * 2"
    d = stated(3, formula, word="Due", formula=formula)
    none = stated(9, "A stay called off owes 0.", word="Due")
    off = {"when": where("=", "X"), "then": {"number": 0}}
    empty = {"when": where("is null", "", "rebate"), "then": {"number": 0}}
    price, rebate = (col(c, "hotel.stays") for c in ("price", "rebate"))
    due = op("-", price, op("*", rebate, {"number": 2}))
    known = {"case": {"branches": [empty], "otherwise": rebate}}
    kept = op("-", price, op("*", known, {"number": 2}))
    wrong = op("*", op("-", price, rebate), {"number": 2})
    said = {"kind": "figure", "table": "hotel.stays", "codes": [quoted("X", "called off")]}

    def figure(otherwise: dict, *branches: dict, **extra) -> dict:
        case = {"case": {"branches": list(branches), "otherwise": otherwise}}
        return said | {"figure": case if branches else otherwise, **extra}

    both = together([d, none])
    on = {"stated": uses("computed", "computed")}
    for right in (figure(due, off, **on), figure(kept, off, **on)):
        found = held_to(both, right)
        assert isinstance(found, ReadCalculation) and found.held is not None, found
    assert codes(held_to(both, figure(wrong, off, **on))) == ["formula"]
    # A rule carried out is such words too; with none, the formula is the figure of every row.
    ruled = figure(due, off, rules=uses("computed"))
    found = held_to(d, ruled, Rule("A stay called off owes 0."))
    assert isinstance(found, ReadCalculation) and found.held is not None, found
    assert "formula" in codes(held_to(d, figure(due, off)))


# ---- a word it is built on -----------------------------------------------------------


def test_a_word_it_is_built_on_is_read_in_all_its_statements():
    gap = stated(5, "The price gap is the stay price less the average rebate.", word="Price gap")
    mean, few = stated(3, MEAN), stated(9, FEW)
    of = {"derive": {"op": "difference", "of": 0, "other": 1}, "label": "price gap"}
    parts = [over("avg", "a", GUESTS, column="price"), over("avg", "b", column="rebate"), of]
    model = Writes(measures(*parts), measures(*parts))
    found = dc.read(model, "m", HOTEL, gap, [gap, mean, few], "the catalog")
    assert found.held is not None, found
    given = json.loads(model.asked[0][0]["content"][0]["text"])
    assert given["others"] == [{"word": WORD, "definition": f"{MEAN}\n{FEW}"}]
    kept = gap.model_copy(update={"calculation": found})
    now = few.model_copy(update={"meaning": "A stay of fewer than 3 guests is left out."})
    assert dc.as_read(HOTEL, kept, [kept, mean, few]) is not None
    for others in ([mean, now], [mean], [mean, few, stated(12, "Staff stays are left out.")]):
        assert dc.as_read(HOTEL, kept, [kept, *others]) is None


@pytest.mark.parametrize(
    "words",
    ["85 per cent of the price", "요금의 85퍼센트", "料金の85パーセント", "85% of the price"],
)
def test_a_share_is_written_with_the_sign_or_in_words(words):
    """And the 1 a written share is put on or taken from is the structure's."""
    d = stated(3, f"{words}.", word="Kept")
    for share in (
        {"number": 0.85},
        op("-", {"number": 1}, op("-", {"number": 1}, {"number": 0.85})),
    ):
        wrote = measures(
            over("sum", "kept", expression=op("*", col("price", "hotel.stays"), share))
        )
        found = held_to(d, wrote)
        assert isinstance(found, ReadCalculation) and found.held is not None, found
    more = op("*", col("price", "hotel.stays"), op("+", {"number": 1}, {"number": 0.85}))
    found = held_to(d, measures(over("sum", "kept", expression=more)))
    assert isinstance(found, ReadCalculation) and found.held is not None, found
    # Another number is none the words write, and theirs is not left out in silence.
    for share in (0.15, 8.5):
        wrote = measures(
            over("sum", "kept", expression=op("*", col("price", "hotel.stays"), {"number": share}))
        )
        assert codes(held_to(d, wrote)) == ["number_invented", "number_unused"]
    # Nor is 1 put on a column.
    wrote = measures(
        over("sum", "kept", expression=op("+", col("price", "hotel.stays"), {"number": 1}))
    )
    assert "number_invented" in codes(held_to(d, wrote))


def test_two_documents_state_one_word_only_where_they_write_the_same_of_it():
    gap = stated(5, "The price gap is the stay price less the average rebate.", word="Price gap")
    mean = stated(3, MEAN)
    copied = stated(1, MEAN, of="memo").model_copy(update={"meaning": "A stay's mean price."})
    named, apart = dc.each_as_one([mean, copied])
    assert (len(named), apart) == (1, [])
    otherwise = stated(1, "The stay price is what a guest paid.", of="memo")
    model = Writes()
    found = dc.read(model, "m", HOTEL, gap, [gap, mean, otherwise], "the catalog")
    assert (found.why, found.detail, model.asked) == ("ambiguous_dependency", [WORD], [])
