"""A formula collected from a native document must refer to its cited observation."""

import pytest

from core.documents.extract import Extraction, formula_in, validate, with_written_formulas
from core.documents.model import Evidence, Segment
from core.knowledge.written_formula import written_formula


def setup(text, quote, occurrence=1):
    seg = Segment(index=4, kind="section", text=text)
    start = -1
    for _ in range(occurrence):
        start = text.index(quote, start + 1)
    found = Evidence(segment=4, quote=quote, start=start, end=start + len(quote), origin="native")
    return seg, found


@pytest.mark.parametrize(
    ("heading", "quote", "unit"),
    [
        ("Vrije plaatsen (VP)", "Reserve on the sailing.", "VP"),
        ("정산 단가", "물류팀이 사용하는 수식입니다.", "PX"),
        ("投入量", "工場の投入量を集計する。", "PX"),
    ],
)
def test_actual_native_citation_distinguishes_same_acronym(heading, quote, unit):
    text = (
        f"Other indicator\nAn unrelated definition.\n{unit} = 9 * alpha\n\n"
        f"{heading}\n{quote}\n{unit} = beta / 3"
    )
    seg, e = setup(text, quote)
    assert formula_in("metric", heading, [unit], seg, e) == f"{unit} = beta / 3"
    other = setup(text, "An unrelated definition.")[1]
    assert formula_in("metric", "Other indicator", [unit], seg, other) == f"{unit} = 9 * alpha"
    assert written_formula([heading, unit], text) is None


def test_opaque_source_two_formulas_without_separator_or_with_stale_quote_are_held():
    t = "A\nScope Q\nSQ = a + b\nOther\nSQ = a - b"
    seg, e = setup(t, "Scope Q")
    assert formula_in("metric", "Scope Q", ["SQ"], seg, e) == ""
    t = "A\nScope Q\nSQ = a + b\n\nOther\nSQ = a - b"
    seg, e = setup(t, "Scope Q")
    for stale in [
        e.model_copy(update={"end": 0}),
        e.model_copy(update={"segment": 99}),
        e.model_copy(update={"quote": "almost the same"}),
        e.model_copy(update={"origin": "vision"}),
    ]:
        assert formula_in("metric", "Scope Q", ["SQ"], seg, stale) == ""
    assert (
        formula_in("metric", "Scope Q", ["SQ"], seg.model_copy(update={"generated": True}), e) == ""
    )


def test_repeated_citation_on_the_page_needs_an_independently_named_equation():
    text = "First\nOn the record.\nRX = v * 2\n\r\nSecond\nOn the record.\nRX = v / 2"
    seg, e = setup(text, "On the record.", 2)
    assert formula_in("definition", "Second", ["RX"], seg, e) == ""


def test_duplicate_direct_and_wrapped_formulas_are_compared_together():
    assert written_formula(["RX"], "RX = arg + 2\n\n" + r"\text{RX} = arg / 2") is None
    assert written_formula(["RX"], "RX = arg + 2\n\n" + r"\text{RX} = arg + 2") == "RX = arg + 2"
    assert written_formula(["RX"], "RX = a / b\nRX = a / b") == "RX = a / b"
    assert written_formula(["RX"], "PRX = a / b\nRX2 = a / b") is None


def test_evidence_includes_two_different_paragraphs_and_cannot_disambiguate():
    text = "Original\nXY = bits / seconds\n\nSecond\nXY = pressure / length"
    quote = "bits / seconds\n\nSecond"
    seg, e = setup(text, quote)
    assert formula_in("definition", "X", ["XY"], seg, e) == ""


def test_live_analysis_and_old_blank_backfill_bind_identically_and_keep_existing_value():
    heading = "Service output"
    text = (
        "Financial output\nFO = a / b\n\nService output\n"
        "The FO recorded ratio.\nFO = measured / held"
    )
    seg, e = setup(text, "The FO recorded ratio.")
    parsed = Extraction.model_validate(
        {
            "summary": "",
            "statements": [
                {
                    "kind": "metric",
                    "term": heading,
                    "text": "The FO recorded ratio.",
                    "quote": e.quote,
                    "segment": 4,
                    "synonyms": ["FO"],
                }
            ],
        }
    )
    [new] = validate(parsed, [seg], set(), set(), "example-").statements
    assert new.formula == "FO = measured / held"
    manual = new.model_copy(update={"formula": "manually recorded prior value"})
    [preserved] = with_written_formulas([manual], lambda _: seg)
    assert preserved.formula == manual.formula
    blank = new.model_copy(update={"formula": ""})
    [restored] = with_written_formulas([blank], lambda _: seg)
    assert blank.shape and "FO" in blank.shape.synonyms
    assert restored.formula == new.formula


def test_missing_equation_below_own_heading_cannot_borrow_another_sections_symbol():
    t = (
        "Symbolic cost (SC)\nA cost is reported per item.\n\nStaff coverage (SC)\n"
        "Report the number of staff on duty.\nSC = on_duty / roster"
    )
    seg, e = setup(t, "A cost is reported per item.")
    assert formula_in("metric", "Symbolic cost", ["SC"], seg, e) == ""
    other = setup(t, "Report the number of staff on duty.")[1]
    assert formula_in("metric", "Staff coverage", ["SC"], seg, other) == "SC = on_duty / roster"


def test_a_formula_in_a_paragraph_of_its_own_is_its_words_while_no_other_word_has_the_name():
    said = "The unit charge (UC) is reported per refill."
    formula = "UC = price / volume"
    for heading in ("", "Unit charge\n\n", "## **Unit charge** (UC)\n\n"):
        seg, e = setup(f"{heading}{said}\n\n{formula}", said)
        assert formula_in("metric", "Unit charge", ["UC"], seg, e) == formula
    # The page gives the name to another word as well: which one the formula is of, it says
    # nowhere, and the one that says it is the one it is in.
    seg, e = setup(f"{said}\n\nUse of credit (UC) is a rate. {formula}", said)
    assert formula_in("metric", "Unit charge", ["UC"], seg, e) == ""
    other = setup(seg.text, "Use of credit (UC) is a rate.")[1]
    assert formula_in("metric", "Use of credit", ["UC"], seg, other) == formula
    # Headed by neither, the page's one formula is of the word whose paragraph it is in.
    rate = "Every month the use of credit (UC) is a rate."
    seg, e = setup(f"{said}\n\n{rate}\n{formula}", rate)
    assert formula_in("metric", "Use of credit", ["UC"], seg, e) == formula
    # A quote of two paragraphs is of neither.
    seg, e = setup(f"{said}\n\nUse of credit (UC)\n{formula}", "refill.\n\nUse of credit (UC)")
    assert formula_in("metric", "Unit charge", ["UC"], seg, e) == ""


def test_a_formula_titled_by_the_whole_word_is_its_own_beside_anothers_of_the_same_name():
    text = (
        "Stock rotation (SR)\nReported monthly.\n\nStock rotation = shipped / inventory\n\n"
        "Service reach (SR)\nSR = served / eligible"
    )
    seg, e = setup(text, "Reported monthly.")
    own = "Stock rotation = shipped / inventory"
    assert formula_in("metric", "Stock rotation", ["SR"], seg, e) == own
    # Titled twice and otherwise, none is.
    seg, e = setup(f"{text}\n\nStock rotation = shipped / sold", "Reported monthly.")
    assert formula_in("metric", "Stock rotation", ["SR"], seg, e) == ""


def test_evidence_whose_words_are_not_at_its_place_says_nothing_of_the_place():
    seg, e = setup("Scope Q\nSQ = a + b\n\nOther\nSQ = a - b", "Scope Q")
    assert formula_in("metric", "Scope Q", ["SQ"], seg, e) == "SQ = a + b"
    moved = e.model_copy(update={"quote": "Scope R"})
    assert formula_in("metric", "Scope Q", ["SQ"], seg, moved) == ""


def test_a_scanned_page_is_read_as_one_of_text_is():
    text = "Reach (RC)\nWho is served.\nRC = a / b\n\nRecall (RC)\nWho is found.\nRC = c / d"
    for quote, own in (("Who is served.", "RC = a / b"), ("Who is found.", "RC = c / d")):
        seg, e = setup(text, quote)
        term = "Reach" if own.endswith("b") else "Recall"
        for page in (seg, seg.model_copy(update={"origin": "vision"})):
            at = e.model_copy(update={"origin": page.origin})
            assert formula_in("metric", term, ["RC"], page, at) == own


def test_repeated_sentence_cannot_override_another_blocks_explicit_metric_title():
    text = (
        "Service reach (SR)\nThe SR value is reported monthly.\nSR = served / eligible\n\n"
        "Stock rotation (SR)\nThe SR value is reported monthly.\n"
        "Stock rotation = shipped / inventory"
    )
    seg, e = setup(text, "The SR value is reported monthly.")
    assert (
        formula_in("metric", "Stock rotation", ["SR"], seg, e)
        == "Stock rotation = shipped / inventory"
    )


def test_separate_native_equation_explicitly_naming_its_metric_is_retained():
    text = (
        "Tray count (TC)\nThe TC counts trays in the warehouse.\n\nTray count = stocked + reserved"
    )
    seg, e = setup(text, "The TC counts trays in the warehouse.")
    assert formula_in("metric", "Tray count", ["TC"], seg, e) == "Tray count = stocked + reserved"


def test_nonheading_definition_does_not_adopt_different_metrics_only_alias_equation():
    text = (
        "The stock ratio (SR) is recorded in the stock ledger.\n\n"
        "Service reach (SR)\nSR = served / eligible"
    )
    seg, e = setup(text, "The stock ratio (SR) is recorded in the stock ledger.")
    assert formula_in("metric", "Stock ratio", ["SR"], seg, e) == ""


def test_wrapped_equal_aliases_produce_a_stable_preferred_title():
    raw = "\n".join(
        [r"\text{Service reach} = served / eligible", r"\mathrm{SR} = served / eligible"]
    )
    assert (
        written_formula(["Service reach", "SR"], raw) == r"\text{Service reach} = served / eligible"
    )


def test_metric_title_must_be_the_entire_equation_lhs_across_paragraphs():
    quote = "Coverage ratio = served / eligible"
    text = f"Reach\n{quote}\n\nPotential reach\nPotential reach = inquiries / visitors"
    seg, e = setup(text, quote)
    assert formula_in("metric", "Reach", ["Coverage ratio"], seg, e) == quote


@pytest.mark.parametrize("command", ["text", "mathrm", "textit", "textbf", "operatorname"])
def test_separated_equation_with_complete_tex_title(command):
    quote = "The TC counts trays in the warehouse."
    equation = "\\" + command + "{Tray count} = stocked + reserved"
    seg, e = setup("Tray count (TC)\n" + quote + "\n\n" + equation, quote)
    assert formula_in("metric", "Tray count", ["TC"], seg, e) == equation


def test_cited_equation_precedes_explicit_title_in_another_revision_block():
    quote = "Coverage ratio = served / eligible"
    text = (
        "Current reporting guide\nReach is also called Coverage ratio.\n"
        + quote
        + "\n\nArchived reporting guide\nReach = inquiries / visitors"
    )
    seg, e = setup(text, quote)
    assert formula_in("metric", "Reach", ["Coverage ratio"], seg, e) == quote


def test_cited_prefix_retains_complete_equation_and_its_unit_clause():
    quote = "Exposure = dose"
    eq = "Exposure = dose / duration, reported per hour"
    seg, e = setup("Exposure metrics\n" + eq + "\n\nArchived values\nEX = other", quote)
    assert formula_in("metric", "Exposure", ["EX"], seg, e) == eq
