"""A document's formula kept as written and read by code, its grouping kept
(core.knowledge.written_formula): the 2026-12-08 audit's Volatility-Adjusted Spread, read
by the analysis as "Spread Percentage divided by volmeter times 0.1" and computed as a
hundredth of the document's figure; and the forms other formulas of the same documents are
written in. The formulas are of the BIRD-Interact knowledge bases (public)."""

import pytest

from core.knowledge.written_formula import (
    Node,
    agrees,
    arithmetic_of,
    checked,
    evaluate,
    formula_said,
    grouped,
    parse,
    read_formula,
    side_of,
    written_formula,
)

VAS_LINE = (
    "  Definition: Volatility-Adjusted Spread = \\frac{Spread Percentage}{volmeter \\times "
    "0.1}, \\text{where } Spread Percentage \\text{ is the spread as percentage of midpoint "
    "price and } volmeter \\text{ is the volatility or fluctuation rating.}"
)
DOCUMENT = (
    "Volatility-Adjusted Spread\n  Kind: calculation knowledge\n  Description: Normalizes the "
    "spread by the market volatility.\n" + VAS_LINE + "\n  Builds on: Spread Percentage\n"
)


def test_the_formula_is_the_line_after_the_word_kept_as_written():
    found = written_formula(["Volatility-Adjusted Spread", "VAS"], DOCUMENT)
    assert found is not None and found.startswith("Volatility-Adjusted Spread = \\frac{")
    assert found.endswith("fluctuation rating.}")
    assert arithmetic_of(found) == ["\\frac{Spread Percentage}{volmeter \\times 0.1}"]
    # A word said nowhere with "=" after it has no formula; nor one inside another word.
    assert written_formula(["Spread Percentage"], DOCUMENT) is None
    assert written_formula(["Spread"], "Bid-Spread = 2") is None


def test_analysis_and_rereading_recover_a_typeset_definition_from_its_own_segment():
    from core.documents.extract import Extraction, validate, with_written_formulas
    from core.documents.model import Segment

    line = r"\text{MFR} = \frac{\text{mass}}{\text{flow} \times 10}$, where flow is per hour."
    segment = Segment(
        index=7,
        kind="section",
        title="",
        text="Mass-flow ratio (MFR)\nThe ratio for the pump.\n$" + line,
    )
    parsed = Extraction.model_validate(
        {
            "summary": "",
            "statements": [
                {
                    "kind": "metric",
                    "term": "Mass-flow ratio (MFR)",
                    "text": "The measured ratio.",
                    "quote": "The ratio for the pump.",
                }
            ],
        }
    )
    [metric] = validate(parsed, [segment], set(), set(), "b-").statements
    assert metric.formula == line
    assert metric.evidence.segment == 7
    [reread] = with_written_formulas(
        [metric.model_copy(update={"formula": ""})], lambda i: segment if i == 7 else None
    )
    assert reread.formula == line
    [node] = read_formula(reread.formula)
    assert evaluate(node, {"mass": 60, "flow": 3}) == 2


@pytest.mark.parametrize(
    "line",
    [
        r"\text{Flow Rate} = 4",
        r"\text{MFR_previous} = 4",
        r"\text{AMFR} = 4",
        r"\text{MFR} == 4",
        r"\text{MFR}" "\n" "= 4",
        r"\frac{\text{MFR}}{flow} = 4",
        r"$x + \text{MFR} = 4$",
        r"$Z = x$ if MFR = 4",
        r"$\text{MFR} = 4$" "\n" r"$\text{MFR} = 5$",
    ],
)
def test_a_different_or_compared_typeset_expression_is_no_definition(line):
    assert written_formula(["Mass-flow ratio (MFR)"], line) is None


def test_a_unit_in_parentheses_does_not_make_an_unrelated_equation_the_metrics():
    line = r"$\text{MS} = gains / losses$"
    assert written_formula(["Response time (MS)"], line) is None
    assert written_formula(["Response time (MS)", "MS"], line)


def test_the_denominator_keeps_its_group():
    [vas] = read_formula(written_formula(["Volatility-Adjusted Spread"], DOCUMENT) or "")
    assert vas.names() == ["Spread Percentage", "volmeter"]
    # The audit's example: 2 / (4 x 0.1) is 5, never (2 / 4) x 0.1 = 0.05.
    assert evaluate(vas, {"Spread Percentage": 2, "volmeter": 4}) == pytest.approx(5.0)
    assert vas == Node(
        op="/",
        left=Node(name="Spread Percentage"),
        right=Node(op="*", left=Node(name="volmeter"), right=Node(number=0.1)),
    )
    assert agrees("\\frac{Spread Percentage}{volmeter \\times 0.1}", vas)


@pytest.mark.parametrize(
    ("arithmetic", "values", "expected"),
    [
        ("\\text{BwidthPct} \\times \\frac{\\text{DataSizeMB}}{\\text{DurMin}}",
         {"BwidthPct": 2, "DataSizeMB": 9, "DurMin": 3}, 6),
        ("\\text{RiskAssess} \\times \\text{CtrlEff}^{-1}",
         {"RiskAssess": 6, "CtrlEff": 3}, 2),
        ("\\frac{\\text{CostUSD}}{\\text{PenUSD} + 1}", {"CostUSD": 10, "PenUSD": 4}, 2),
        ("\\text{DTE} \\times (1 - \\text{RtryTally} / (\\text{ErrTally} + 1))",
         {"DTE": 10, "RtryTally": 2, "ErrTally": 3}, 5),
        ("0.4 \u00d7 \\frac{credscore}{850} + 0.6 \u00d7 (1 - CUR)",
         {"credscore": 425, "CUR": 0.5}, 0.5),
        ("\\frac{FacetFaces}{FacetVerts \\times FacetResMm^2} \\times 10^3",
         {"FacetFaces": 8, "FacetVerts": 2, "FacetResMm": 2}, 1000),
        ("\\frac{TexPix}{FacetFaces \\times FacetResMm} \\times 10^{-2}",
         {"TexPix": 600, "FacetFaces": 2, "FacetResMm": 3}, 1),
        ("arbpotential + xexchband + (fundgap \\times 2) + basisgap",
         {"arbpotential": 1, "xexchband": 2, "fundgap": 3, "basisgap": 4}, 13),
        ("\\left(SQS \\times 0.4\\right) + \\left(MFS \\times 0.4\\right) - 5 \\times SCE",
         {"SQS": 10, "MFS": 5, "SCE": 1}, 1),
        ("\\frac{\\text{Monthly Housing Payment}}{\\text{Monthly Income}} \u00d7 100\\%",
         {"Monthly Housing Payment": 1, "Monthly Income": 4}, 25),
        ("EquipStatus\\_value / 2", {"EquipStatus_value": 3}, 1.5),
        ("-a + b", {"a": 1, "b": 3}, 2),
        ("\\frac{SSE_{avg} + FRAI}{2}", {"SSE_avg": 1, "FRAI": 3}, 2),
        ("$\\frac{\\text{BwHz}}{\\text{CenterFreqMhz} \\times 1{,}000}$",
         {"BwHz": 4000, "CenterFreqMhz": 2}, 2),
        # "\\text" through an unescaped JSON string: a tab and "ext".
        ("\\frac{\text{RCP}}{100}", {"RCP": 50}, 0.5),
    ],
)  # fmt: skip
def test_the_forms_the_documents_write_their_arithmetic_in(arithmetic, values, expected):
    node = parse(arithmetic)
    assert node is not None
    assert evaluate(node, values) == pytest.approx(expected)
    assert set(node.names()) == set(values)
    assert agrees(arithmetic, node)


@pytest.mark.parametrize(
    "arithmetic",
    [
        "\\frac{SQS \\times \\sqrt[3]{CoverPct}}{SpanMin}",  # a cube root
        "MCR \\times \\left(1 + \\exp\\left(-GeomDeltaMm\\right)\\right)",  # an exponential
        "\\text{RES} \\times \\begin{cases} 2 & \\text{if a} \\\\ 1 \\end{cases}",  # a case
        "\\frac{|entryquote - stopquote|}{2}",  # an absolute value
        "(\\frac{PointDense}{CloudDense})^{0.3}",  # a fractional power other than a square root
        "a + ",  # cut off
        "(a + b",  # unclosed
    ],
)
def test_what_the_reader_does_not_read_is_no_formula(arithmetic):
    assert parse(arithmetic) is None


@pytest.mark.parametrize(
    "arithmetic",
    [
        # Functions, as a cybermarket formula writes them: never COUNT times txregistry.
        "\\frac{COUNT(txregistry)}{(MAX(eventstamp) - MIN(eventstamp))}",
        "Spread Percentage (SP) / volmeter",  # an aside
        "Price \\times 10\\%",  # a tenth, or ten
        "a \\times 0,5",  # a half, or 0 and 5
        "(" * 40 + "a" + ")" * 40,  # past the groups read through
        "-" * 300 + "a",  # past the tokens read through
    ],
)
def test_what_reads_two_ways_or_past_its_bounds_is_no_formula(arithmetic):
    assert parse(arithmetic) is None


def test_a_comma_inside_a_number_is_no_cut_of_the_formula():
    rate = "Rate = events / users \\times 1,000, per thousand users"
    assert arithmetic_of(rate) == ["events / users \\times 1,000"]
    [node] = read_formula(rate)
    assert evaluate(node, {"events": 3, "users": 6}) == pytest.approx(500)
    # Cut at its comma, "a times 0,5" was a times 0: no order is said of a number read
    # two ways.
    assert formula_said("X = a \\times 0,5") == "X = a \\times 0,5"


def test_the_second_reading_runs_no_code_and_builds_no_number_past_a_float():
    # "a(b)" is a call to Python, as a name before a group is to the reader: no product.
    assert not agrees("a(b)", Node(op="*", left=Node(name="a"), right=Node(name="b")))
    assert agrees("a \\frac{b}{c}", parse("a \\frac{b}{c}") or Node())
    # Exact, 10^300 times 10^300 is an int past any float; read, it is said as written.
    said = formula_said("X = 10^{300} \\times 10^{300}")
    assert said.startswith("X = 10^{300} \\times 10^{300}")


def test_the_order_says_a_number_with_every_digit_written():
    assert grouped(parse("miles \\times 1.609344") or Node()) == "miles * 1.609344"


def test_a_second_equal_side_is_read_on_its_own():
    line = "DTI = \\frac{\\text{Total Monthly Debt Payments}}{\\text{Monthly Income}} = debincratio"
    ratio, held = read_formula(line)
    assert ratio.op == "/" and held == Node(name="debincratio")


def test_a_tree_that_moved_a_group_is_found_by_its_values():
    moved = Node(
        op="*",
        left=Node(op="/", left=Node(name="Spread Percentage"), right=Node(name="volmeter")),
        right=Node(number=0.1),
    )
    assert not agrees("\\frac{Spread Percentage}{volmeter \\times 0.1}", moved)


def test_a_division_by_zero_is_no_value():
    node = parse("a / (b - 1)")
    assert node is not None and evaluate(node, {"a": 1, "b": 1}) is None


def test_an_analysis_keeps_the_formula_its_segment_writes_beside_the_models_words():
    # The audit's case: the reading model said the formula in words and quoted the
    # description; the segment's own line is kept as written, found by code.
    from core.documents.extract import Extraction, validate
    from core.documents.model import Segment

    segment = Segment(index=2, kind="section", title="", text=DOCUMENT)
    said = Extraction.model_validate(
        {
            "summary": "",
            "statements": [
                {
                    "kind": "metric",
                    "term": "Volatility-Adjusted Spread",
                    "text": "Spread Percentage divided by volmeter times 0.1",
                    "quote": "Normalizes the spread by the market volatility.",
                },
                {"kind": "fact", "text": "a fact", "quote": "calculation knowledge"},
            ],
        }
    )
    validated = validate(said, [segment], set(), set(), "b1-")
    metric, fact = validated.statements
    assert metric.formula == written_formula(["Volatility-Adjusted Spread"], DOCUMENT)
    assert metric.text == "Spread Percentage divided by volmeter times 0.1"
    assert fact.formula == ""
    assert "formula" not in fact.model_dump()


def test_a_question_saying_the_word_is_given_the_formula_as_written_and_its_order():
    # The written formula reaches each later path's reading whole, with its order said in
    # brackets, beside the analysis's words that lost the group.
    from test_query_semantics import column, snapshot, table

    from core.knowledge.document_definitions import DocumentDefinition, for_questions, formulas
    from core.query.definition_choice import Uncomputed, document_terms, formula_repair

    stats = table(
        "c.marketstats",
        [
            column("marketstatsmark", "string", "identifier"),
            column("volmeter", "double", "measure"),
        ],
    )
    shot = snapshot([stats])
    vas = DocumentDefinition(
        word="Volatility-Adjusted Spread",
        meaning="Volatility-Adjusted Spread is Spread Percentage divided by volmeter times 0.1.",
        kind="metric",
        document_id="d1",
        document_name="crypto.txt",
        formula=written_formula(["Volatility-Adjusted Spread"], DOCUMENT) or "",
    )
    read = formulas(shot, vas)
    assert read.named == [("c.marketstats", "volmeter")]
    shot._document_definitions = for_questions(shot, [read])
    [term] = document_terms(shot, "Which markets have the lowest Volatility-Adjusted Spread?")
    assert (
        "원문 식: Volatility-Adjusted Spread = \\frac{Spread Percentage}{volmeter \\times 0.1}"
        in (term.meaning)
    )
    assert term.meaning.endswith("(계산 순서, 괄호대로: [Spread Percentage] / (volmeter * 0.1))")
    assert "\\frac{Spread Percentage}" in formula_repair(
        [Uncomputed(read, ("c.marketstats.volmeter",))]
    )
    # A definition of no formula written is given its words as before.
    plain = vas.model_copy(update={"formula": ""})
    assert "formula" not in plain.model_dump()
    shot._document_definitions = for_questions(shot, [formulas(shot, plain)])
    [term] = document_terms(shot, "Volatility-Adjusted Spread by market")
    assert "원문 식" not in term.meaning


def test_the_order_is_written_with_each_group_in_brackets():
    [vas] = read_formula(written_formula(["Volatility-Adjusted Spread"], DOCUMENT) or "")
    assert grouped(vas) == "[Spread Percentage] / (volmeter * 0.1)"
    slip = parse("\\frac{dealcount}{bidunits or askunits} \\times spreadband")
    assert slip is not None
    assert grouped(slip) == "(dealcount / [bidunits or askunits]) * spreadband"
    assert grouped(parse("-a + 2^{-1}") or Node()) == "(-1 * a) + 0.5"


def test_nested_native_square_root_and_fraction_are_independently_checked():
    f = r"X = \frac{2 \sqrt{\frac{mass}{area}}}{\sqrt{count}}"
    result, why = checked(f)
    assert result is not None and not why
    assert result.names() == ["mass", "area", "count"]
    assert evaluate(result, {"mass": 36, "area": 4, "count": 9}) == 2.0
    assert evaluate(result, {"mass": -4, "area": 1, "count": 9}) is None
    assert evaluate(result, {"mass": float("nan"), "area": 1, "count": 9}) is None
    assert checked(r"X = \sqrt[3]{mass}")[0] is None
    assert checked(r"X = \sqrt{mass")[0] is None


@pytest.mark.parametrize(
    "value",
    [
        "x / y.",
        "x / y。",
        r"\[x / y\]",
        r"\(x / y\).",
        r"\[ x / y. \]",
    ],
)
def test_formula_delimiters_do_not_change_the_quoted_arithmetic(value):
    line = "Efficiency = " + value
    assert written_formula(["Efficiency"], line) == line
    assert checked(line) == checked("Efficiency = x / y")
    assert formula_said(line).startswith(line)


@pytest.mark.parametrize("line", [r"\[Efficiency = x / y\]", r"\(\text{Efficiency} = x / y\)."])
def test_outer_math_markers_are_read_as_a_pair(line):
    from core.knowledge.written_formula import titled_formula

    assert written_formula(["Efficiency"], line) == line
    assert titled_formula("Efficiency", line) == line
    assert checked(line) == checked("Efficiency = x / y")


@pytest.mark.parametrize(
    "rhs",
    [r"\[x / y\)", r"\(x / y", r"x / y\]", "x / y...", "x / y. +", r"x^{0.50000000000000001}"],
)
def test_incomplete_maths_and_inexact_half_powers_are_not_equations(rhs):
    assert checked("Ratio = " + rhs)[0] is None


@pytest.mark.parametrize("exponent", ["0.5", "0.50", ".5"])
def test_positive_half_power_keeps_the_same_domain_as_a_square_root(exponent):
    found, why = checked(r"Scale = (\frac{density}{capacity})^{" + exponent + "}")
    assert found and not why
    assert found == parse(r"\sqrt{\frac{density}{capacity}}")
    assert evaluate(found, {"density": 36, "capacity": 4}) == 3.0
    assert evaluate(found, {"density": -1, "capacity": 4}) is None
    assert evaluate(found, {"density": 0, "capacity": 0}) is None


@pytest.mark.parametrize(
    "line",
    [
        r"\[Rate = x/y\], where y is the elapsed time.",
        r"\(Rate = x/y\), measured per hour.",
        r"Rate = \(x/y\), where y is the elapsed time.",
    ],
)
def test_outer_delimiters_do_not_hide_the_end_of_the_formula(line):
    assert written_formula(["Rate"], line) == line
    assert checked(line) == checked("Rate = x/y")


@pytest.mark.parametrize(
    "line",
    [
        r"\[Rate = x/y..\]",
        "Rate = x/y..",
        "Rate = x/y == z.",
        "Rate = x/y =",
        r"\(Rate = x/y\) + tax.",
        r"Rate = \(x / y\]",
    ],
)
def test_a_stop_does_not_hide_an_incomplete_equation_or_a_later_operand(line):
    assert checked(line)[0] is None


@pytest.mark.parametrize(
    ("side", "marks", "names"),
    [
        ("price * nights", "multiplies", ["price", "nights"]),
        ("a**2 + b**2", "multiplies", ["a", "b"]),
        ("price \u00b7 nights", "multiplies", ["price", "nights"]),
        ("2\u00b7(price - tax)", "multiplies", ["price", "tax"]),
        ("\\text{room price} \\cdot \\text{nights}", "multiplies", ["room price", "nights"]),
        ("price/nights", "divides", ["price", "nights"]),
        ("(revenue - tax)/2", "divides", ["revenue", "tax"]),
        ("\\frac{revenue}{nights}", "divides", ["revenue", "nights"]),
        ("the revenue of rooms/nights", "divides", ["the revenue of rooms", "nights"]),
        ("the total of **paid amount**", "", ["the total of paid amount"]),
        ("**결제 금액**의 합", "", ["결제 금액의 합"]),
        ("inbound\u00b7outbound quantity", "", ["inbound", "outbound quantity"]),
        ("card/cash payments", "listed", ["card"]),
        # The phrase ends in one of the words before it: the same thing over another.
        ("guests/all guests", "divides", ["guests", "all guests"]),
    ],
)
def test_what_one_side_is_made_of_is_told_by_its_marks_in_any_script(side, marks, names):
    read = side_of(side)
    said = {"divides": read.divides, "multiplies": read.multiplies, "listed": read.listed}
    assert [mark for mark, there in said.items() if there] == ([marks] if marks else [])
    assert read.names == names
