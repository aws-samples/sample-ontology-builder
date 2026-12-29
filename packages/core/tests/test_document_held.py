"""A document's formula held as an executable definition for a question saying its word
(core.query.document_held): read by code with its grouping kept, its names bound to one
table's columns of numbers, checked on small values, referenced by id from the spec and
expanded by the code, its value the formula's as written; and what is not minted, with why
(2026-12-08 audit: the Volatility-Adjusted Spread computed as a hundredth of the
document's figure). Synthetic tables only; the formulas' forms are BIRD-Interact's."""

from datetime import date

import pytest
from test_query_semantics import column, loaded, snapshot, table
from trino_duckdb import to_duckdb

from core.analysis.json_text import JsonField
from core.documents.model import ExampleApart
from core.knowledge.document_definitions import DocumentDefinition, for_questions, formulas
from core.knowledge.edit import TermAdd, apply_changes
from core.knowledge.json_columns import with_field_columns
from core.query.definition_choice import document_terms, with_document_held
from core.query.document_held import Minted, document_id, minted
from core.query.held import held_in, reference, shown
from core.query.plan import compile_plan
from core.query.plan.held import placed
from core.query.spec import QuerySpec

BOOKS = "c.books"
STATS = "c.stats"
KNOWN = snapshot(
    [
        table(
            BOOKS,
            [
                column("market", "string", "code", values=["A", "B"]),
                column("biddepth", "double", "measure"),
                column("askdepth", "double", "measure"),
                column("note", "string", "attribute"),
            ],
        ),
        table(
            STATS, [column("volmeter", "double", "measure"), column("note", "string", "attribute")]
        ),
    ]
)


def _doc(word: str, formula: str) -> DocumentDefinition:
    return DocumentDefinition(
        word=word,
        meaning=f"{word} as the document says it in words.",
        kind="metric",
        document_id="kb",
        document_name="crypto.txt",
        formula=formula,
    )


IMBALANCE = _doc(
    "Order Book Imbalance Ratio",
    "Order Book Imbalance Ratio = \\frac{biddepth - askdepth}{biddepth + askdepth}, \\text{where}"
    " biddepth is the depth on the bid side (rsi14spot aside).",
)
VAS = _doc(
    "Volatility-Adjusted Spread",
    "Volatility-Adjusted Spread = \\frac{Spread Percentage}{volmeter \\times 0.1}",
)


def test_a_formula_of_one_table_s_columns_is_minted_as_written():
    held = minted(KNOWN, IMBALANCE).held
    assert held is not None
    assert held.id == document_id("kb", "Order Book Imbalance Ratio") and held.id.startswith("doc:")
    assert held.kind == "figure" and held.table == BOOKS and held.whole
    assert held.words == IMBALANCE.formula
    assert held.figure is not None and held.figure.op == "/"
    assert held.figure.left is not None and held.figure.left.op == "-"
    assert held.figure.right is not None and held.figure.right.op == "+"
    # The same document and word, the same id, whatever its words.
    assert minted(KNOWN, IMBALANCE.model_copy(update={"meaning": "other"})).held == held


@pytest.mark.parametrize(
    ("formula", "why"),
    [
        ("", "no_formula"),
        ("X = \\exp{biddepth}", "unread"),
        # Spread Percentage is a definition the document hides, not a column.
        (VAS.formula, "name_unbound"),
        ("X = note / 2", "name_ambiguous"),
        ("X = biddepth / volmeter", "tables_apart"),
        ("X = 2 / 4", "no_column"),
        # A rule the words after it say, with a number of its own: not the formula's.
        ("X = 0.4 * biddepth, \\text{where each component is capped at 1.0}", "clause_number"),
    ],
)
def test_what_is_not_minted_says_why(formula, why):
    found = minted(KNOWN, _doc("X", formula))
    assert found.held is None and found.why == why


def test_a_column_not_of_numbers_is_no_figure():
    one = snapshot(
        [table(BOOKS, [column("market", "string", "code"), column("depth", "double", "measure")])]
    )
    assert minted(one, _doc("X", "X = market / depth")).why == "not_number"


ROWS = {
    BOOKS: [("A", 3.0, 1.0, "x"), ("A", 1.0, 3.0, "y"), ("B", 6.0, 2.0, "z")],
    STATS: [(2.0, "x")],
}


def test_the_spec_refers_to_it_and_the_code_computes_the_formula_s_value():
    held = minted(KNOWN, IMBALANCE).held
    assert held is not None
    spec = QuerySpec.model_validate(
        {
            "answerable": True,
            "measures": [
                {
                    "table": BOOKS,
                    "aggregation": "avg",
                    "expression": {"definition": held.id},
                    "label": "imbalance",
                }
            ],
            "dimensions": [{"table": BOOKS, "column": "market", "label": "market"}],
        }
    )
    put = placed(spec, {held.id: held})
    assert not put.unknown and not put.misplaced
    # Said as the document's (figure.document_definition_used), never as this conversation's.
    assert [n.code for n in put.notes] == []
    result = compile_plan(KNOWN, put.spec, today_is=date(2026, 12, 8))
    with loaded(KNOWN, ROWS) as db:
        rows = dict(db.execute(to_duckdb(result.sql)).fetchall())
    # (3 - 1) / (3 + 1) = 0.5 and (1 - 3) / (1 + 3) = -0.5: A averages 0; B is 4 / 8.
    assert rows == {"A": pytest.approx(0.0), "B": pytest.approx(0.5)}


def test_a_question_saying_the_word_holds_it_and_the_writer_is_shown_its_id():
    question = "Which market has the highest Order Book Imbalance Ratio?"
    shot = KNOWN.model_copy()
    shot._document_definitions = for_questions(
        shot, [formulas(shot, IMBALANCE), formulas(shot, VAS)]
    )
    terms = document_terms(shot, question)
    kept = apply_changes(shot, [TermAdd(term=t) for t in terms])
    kept._document_definitions = shot._document_definitions
    held = with_document_held(kept, question)
    expected = minted(KNOWN, IMBALANCE).held
    assert expected is not None
    assert held_in(held) == {expected.id: expected}
    assert shown(held) == {"order book imbalance ratio": expected}
    assert reference(expected)["definition"].startswith("doc:")
    # The term keeps the document's words and its formula as written.
    [term] = [t for t in held.terms if t.held is not None]
    assert "원문 식: Order Book Imbalance Ratio = \\frac{biddepth - askdepth}" in term.meaning
    # A question not saying it holds nothing; one whose formula is not minted, nothing.
    assert held_in(with_document_held(kept, "markets by note")) == {}
    vas_question = "Which market has the lowest Volatility-Adjusted Spread?"
    vas_terms = document_terms(shot, vas_question)
    vas_kept = apply_changes(shot, [TermAdd(term=t) for t in vas_terms])
    vas_kept._document_definitions = shot._document_definitions
    assert held_in(with_document_held(vas_kept, vas_question)) == {}


def test_the_writer_is_given_its_words_its_id_and_the_rule_and_schema_of_references():
    from core.query import intent

    question = "Which market has the highest Order Book Imbalance Ratio?"
    shot = KNOWN.model_copy()
    shot._document_definitions = for_questions(shot, [formulas(shot, IMBALANCE)])
    kept = apply_changes(shot, [TermAdd(term=t) for t in document_terms(shot, question)])
    kept._document_definitions = shot._document_definitions
    held = with_document_held(kept, question)
    expected = minted(KNOWN, IMBALANCE).held
    assert expected is not None
    [said] = [t for t in intent.catalog(held)["terms"] if t["term"] == IMBALANCE.word]
    assert said["definition"] == expected.id and said["reads"] == "figure"
    assert said["table"] == BOOKS and "원문 식" in said["meaning"]
    assert "a formula a document" in intent.system_for(held)
    assert "a formula a document" not in intent.system_for(kept)


# A formula whose name is another definition's word (its abbreviation, or its whole word):
# that definition's formula in its place, read by code (composed).
DEPTH = _doc("Total Book Depth (TBD)", "TBD = biddepth + askdepth")
SKEW = _doc("Depth Skew Index (DSI)", "DSI = \\frac{biddepth - askdepth}{TBD}")


def test_a_name_that_is_another_definition_s_word_is_its_formula_composed():
    held = minted(KNOWN, SKEW, [DEPTH, SKEW]).held
    assert held is not None and held.table == BOOKS
    # The whole's formula as written, then each part's.
    assert held.words == f"{SKEW.formula}; {DEPTH.formula}"
    assert held.figure is not None and held.figure.op == "/"
    assert held.figure.right is not None and held.figure.right.op == "+"
    # Its whole word says it as well as its abbreviation.
    by_word = _doc("Y", "Y = 2 \\times Total Book Depth")
    assert minted(KNOWN, by_word, [DEPTH]).held is not None
    # Without the other definition, its name is no column.
    assert minted(KNOWN, SKEW).why == "name_unbound"
    # Computed as written: (3 - 1) / (3 + 1), (1 - 3) / 4 and (6 - 2) / 8.
    spec = QuerySpec.model_validate(
        {
            "answerable": True,
            "measures": [
                {
                    "table": BOOKS,
                    "aggregation": "avg",
                    "expression": {"definition": held.id},
                    "label": "skew",
                }
            ],
            "dimensions": [{"table": BOOKS, "column": "market", "label": "market"}],
        }
    )
    put = placed(spec, {held.id: held})
    result = compile_plan(KNOWN, put.spec, today_is=date(2026, 12, 8))
    with loaded(KNOWN, ROWS) as db:
        rows = dict(db.execute(to_duckdb(result.sql)).fetchall())
    assert rows == {"A": pytest.approx(0.0), "B": pytest.approx(0.5)}


@pytest.mark.parametrize(
    ("others", "why"),
    [
        # A part the reader cannot mint is the whole's reason, said as the part's.
        ([_doc("Total Book Depth (TBD)", "TBD = \\exp{biddepth}")], "part_unread"),
        ([_doc("Total Book Depth (TBD)", "")], "part_no_formula"),
        # A part of another table's columns: the whole is of two tables.
        ([_doc("Total Book Depth (TBD)", "TBD = volmeter")], "tables_apart"),
        # Two definitions saying the name: which, nobody can tell.
        ([DEPTH, _doc("Trade Book Delta (TBD)", "TBD = biddepth")], "name_ambiguous"),
        # A definition read again inside itself.
        ([_doc("Total Book Depth (TBD)", "TBD = DSI + 1")], "part_cycle"),
    ],
)
def test_a_composed_formula_not_minted_says_why(others, why):
    found = minted(KNOWN, SKEW, [SKEW, *others])
    assert found.held is None and found.why == why


def test_a_formula_whose_document_works_it_out_otherwise_is_not_minted():
    """Nor is what another formula makes of it: which figure is meant is its owner's to say."""
    two = {"example_apart": ExampleApart(by_rule="4", written="5")}
    depth, skew = DEPTH.model_copy(update=two), SKEW.model_copy(update=two)
    assert minted(KNOWN, depth, [depth]) == Minted(None, "example_apart")
    assert minted(KNOWN, SKEW, [SKEW, depth]) == Minted(None, "part_example_apart")
    assert minted(KNOWN, skew, [skew, DEPTH]) == Minted(None, "example_apart")
    assert minted(KNOWN, DEPTH, [skew, DEPTH]).held is not None


def test_a_name_another_documents_rule_also_has_is_its_definitions():
    """What a rule of the handbook says of the depth is no second definition of it."""
    rule = _doc("Total Book Depth (TBD)", "").model_copy(
        update={
            "document_id": "handbook",
            "meaning": "Total Book Depth is reported to the desk every hour.",
            "partial": {"mapped": False, "assigns": "Total Book Depth"},
        }
    )
    shot = KNOWN.model_copy()
    held = [formulas(shot, d) for d in (SKEW, rule, DEPTH)]
    read = for_questions(shot, held)
    assert minted(shot, read[0], read).held == minted(KNOWN, SKEW, [SKEW, DEPTH]).held
    # Where no other defines the name, nobody can tell what it computes by.
    assert minted(shot, SKEW, for_questions(shot, held[:2])).why == "part_no_formula"


def test_a_column_of_the_name_is_read_before_a_definition_of_it():
    # "biddepth" is a column: a definition of that word does not stand in for it.
    shadow = _doc("biddepth", "biddepth = askdepth * 2")
    held = minted(KNOWN, IMBALANCE, [IMBALANCE, shadow]).held
    assert held == minted(KNOWN, IMBALANCE).held


def test_a_question_saying_a_composed_word_holds_it_with_the_other_documents_definitions():
    question = "Which market has the highest Depth Skew Index?"
    shot = KNOWN.model_copy()
    shot._document_definitions = for_questions(shot, [formulas(shot, SKEW), formulas(shot, DEPTH)])
    kept = apply_changes(shot, [TermAdd(term=t) for t in document_terms(shot, question)])
    kept._document_definitions = shot._document_definitions
    expected = minted(KNOWN, SKEW, [SKEW, DEPTH]).held
    assert expected is not None
    assert held_in(with_document_held(kept, question)) == {expected.id: expected}


# A formula naming a JSON column's fields (BIRD-Interact's "levratio" of risk_profile):
# the fields as the QuerySpec path reads them (core.knowledge.json_columns).
RISK = "c.risk"
FIELDED = snapshot(
    [
        table(
            RISK,
            [
                column("market", "string", "code", values=["A", "B"]),
                column(
                    "profile",
                    "string",
                    "attribute",
                    json_fields=[
                        JsonField(path=["levratio"], kind="number", seen=3),
                        JsonField(path=["margin", "used"], kind="number", seen=3),
                        JsonField(path=["band"], kind="text", seen=3, values=["low", "high"]),
                    ],
                ),
                column("capital", "double", "measure"),
            ],
        )
    ]
)


def test_a_name_that_is_a_json_field_is_that_field_as_the_spec_path_reads_it():
    leaf = minted(FIELDED, _doc("Leverage Load", "Leverage Load = levratio \\times capital")).held
    assert leaf is not None and leaf.table == RISK and leaf.figure is not None
    named = {e.column.column for e in (leaf.figure.left, leaf.figure.right) if e and e.column}
    assert named == {"profile.levratio", "capital"}
    # Its column and path, as the field column is named.
    full = minted(FIELDED, _doc("Margin Share", "Margin Share = profile.margin.used / capital"))
    assert full.held is not None
    # A field of text is no figure; a name no field ends with is no field.
    assert minted(FIELDED, _doc("X", "X = band / capital")).why == "not_number"
    assert minted(FIELDED, _doc("X", "X = levmax / capital")).why == "name_unbound"
    # Computed as written on the view the spec path reads.
    spec = QuerySpec.model_validate(
        {
            "answerable": True,
            "measures": [
                {
                    "table": RISK,
                    "aggregation": "sum",
                    "expression": {"definition": leaf.id},
                    "label": "load",
                }
            ],
            "dimensions": [{"table": RISK, "column": "market", "label": "market"}],
        }
    )
    view = with_field_columns(FIELDED)
    put = placed(spec, {leaf.id: leaf})
    result = compile_plan(view, put.spec, today_is=date(2026, 12, 8))
    rows = {
        RISK: [
            ("A", '{"levratio": 2, "margin": {"used": 1}, "band": "low"}', 10.0),
            ("A", '{"levratio": 3, "margin": {"used": 1}, "band": "high"}', 1.0),
            ("B", '{"levratio": 0.5, "margin": {"used": 1}, "band": "low"}', 4.0),
        ]
    }
    with loaded(FIELDED, rows) as db:
        got = dict(db.execute(to_duckdb(result.sql)).fetchall())
    assert got == {"A": pytest.approx(23.0), "B": pytest.approx(2.0)}


def test_a_last_key_two_fields_or_a_column_end_with_is_neither():
    two = FIELDED.model_copy(deep=True)
    two.tables[0].columns.append(
        column(
            "other",
            "string",
            "attribute",
            json_fields=[JsonField(path=["levratio"], kind="number", seen=3)],
        )
    )
    assert minted(two, _doc("X", "X = levratio * 2")).why == "name_unbound"
    # Its full name still says which.
    assert minted(two, _doc("X", "X = other.levratio * 2")).held is not None
    shadowed = FIELDED.model_copy(deep=True)
    shadowed.tables[0].columns.append(column("levratio", "double", "measure"))
    held = minted(shadowed, _doc("X", "X = levratio * 2")).held
    assert held is not None and held.figure is not None and held.figure.left is not None
    assert held.figure.left.column is not None and held.figure.left.column.column == "levratio"


def test_native_square_root_is_preserved_when_composed_into_another_definition():
    root = _doc("Root Depth (RD)", r"RD = \sqrt{biddepth}")
    total = _doc("Normalized Depth", r"Normalized Depth = RD / askdepth")
    got = minted(KNOWN, total, [root])
    assert got.held is not None
    assert got.held.figure.left.sqrt.column.column == "biddepth"
    assert got.held.figure.right.column.column == "askdepth"


def _split_record(*, third=False):
    from test_query_semantics import join

    from core.knowledge.model import Concept, ConceptBinding
    from core.query.join_contract import JoinVerification, signature

    def part(name, identifier, amount):
        return table(
            name,
            [column(identifier, "string", "identifier"), column(amount, "double", "measure")],
            key_columns=[identifier],
            key_verified=True,
        )

    base = part("c.products", "sku", "price")
    parts = [part("c.rates", "product", "rate")]
    if third:
        parts.append(part("c.fees", "item", "fee"))
    view = snapshot([base, *parts])
    bindings = [
        ConceptBinding(table=base.id, columns=["sku"], identity=True, identity_scope="products")
    ]

    def link(child, parent):
        ref, key = child.key_columns[0], parent.key_columns[0]
        edge = join(child.id, parent.id, (ref, key))
        edge.parent_unique = edge.inner_safe = True
        edge.cardinality = "1:1"
        edge.coverage = 1.0
        edge.verification = JoinVerification(
            measured_at=view.created_at,
            project_id=view.project_id,
            source_id=child.source_id,
            signature=signature(edge.pairs, []),
            child_sampled=False,
            all_child_rows_matched=True,
            child_types={ref: "string"},
            parent_types={key: "string"},
        )
        view.joins.append(edge)
        return edge.id

    for t in parts:
        bindings.append(
            ConceptBinding(
                table=t.id, columns=t.key_columns, join=link(t, base), identity_scope="products"
            )
        )
        if third:
            link(base, t)
    view.concepts = [Concept(name="product", label="Product", bindings=bindings)]
    d = _doc("Cost", "Cost = price * rate" + (" + fee" if third else ""))
    d.named = [(t.id, t.columns[1].name) for t in view.tables]
    return view, d


@pytest.mark.parametrize("third", [False, True])
def test_a_verified_split_record_binds_by_concept_and_keeps_its_routes(third):
    from test_query_semantics import run

    from core.query.document_calculation import alone

    view, d = _split_record(third=third)
    held = minted(view, d).held
    assert held and held.figure
    assert held.table == ("c.products" if third else "c.rates")
    assert {name for _, name in held.figure.columns()} == {c for _, c in d.named}
    rows = {"c.products": [("a", 20), ("b", 10)], "c.rates": [("b", 3), ("a", 2)]}
    if third:
        rows["c.fees"] = [("a", 1), ("b", 5)]
    assert run(view, alone(held), rows) == [(38.0 if third else 35.0,)]
    assert all(
        edge.id in held.figure.model_dump_json()
        for edge in view.joins
        if edge.child_table == held.table
    )


@pytest.mark.parametrize(
    "fault",
    [
        "ambiguous",
        "wrong_key",
        "unmatched",
        "sampled",
        "many",
        "unverified",
        "scope",
        "missing_link",
        "source",
        "partition",
        "pending",
        "number",
        "reverse",
    ],
)
def test_relationship_coverage_alone_cannot_bind_a_split_record(fault):
    view, d = _split_record(third=fault == "reverse")
    edge = view.joins[0]
    if fault == "ambiguous":
        view.joins.append(edge.model_copy(update={"id": "another"}))
    elif fault == "wrong_key":
        view.concepts[0].bindings[1].columns = ["another"]
    elif fault == "unmatched":
        edge.verification.all_child_rows_matched = False
    elif fault == "sampled":
        edge.verification.child_sampled = True
    elif fault == "many":
        edge.cardinality = "N:1"
    elif fault == "unverified":
        view.tables[1].key_verified = False
    elif fault == "scope":
        view.concepts[0].bindings[1].identity_scope = "warehouse"
    elif fault == "missing_link":
        view.concepts.clear()
    elif fault == "source":
        d.named.pop()
    elif fault == "partition":
        view.tables[1].latest_partition = {"day": "2025-05-10"}
    elif fault == "pending":
        d.pending = ["competing"]
    elif fault == "number":
        d.formula = "Cost = (1 - rate) * price, each factor is capped at 1.0"
    elif fault == "reverse":
        view.joins.pop()
    assert minted(view, d).held is None
