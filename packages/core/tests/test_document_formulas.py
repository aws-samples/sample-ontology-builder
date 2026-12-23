"""A document's formula over the catalog's columns ("CCS equals (1 minus FalsePosProb)
times DecodeConf"), read by no structure and of no figure of the data: a question saying
its word, by any form ("CCS"), is given the document's words and the columns they name,
and the formulas those words build on; the SQL path writes it (2026-12-02, BIRD-Interact:
every formula of the knowledge base was asked back as unknown)."""

from test_query_semantics import column, snapshot, table

from core.knowledge.document_definitions import (
    QUOTED,
    DocumentDefinition,
    as_quoted,
    for_questions,
    formulas,
    read_unread,
    still_held,
    within_view,
)
from core.query.definition_choice import (
    document_terms,
    used_definition_notes,
    word_forms,
)

SIGNALS = table(
    "lab.signals",
    [
        column("SignalId", "string", "identifier"),
        column("FalsePosProb", "double", "measure"),
        column("DecodeConf", "double", "measure"),
        column("SnrDb", "double", "measure"),
        column("status", "string", "attribute"),
    ],
)
OTHERS = [table(f"lab.t{i}", [column("status", "string", "attribute")]) for i in range(4)]
SHOT = snapshot([SIGNALS, *OTHERS])


def _said(word, meaning, **extra):
    return DocumentDefinition(
        word=word, meaning=meaning, kind="metric", document_id="d1", document_name="KB", **extra
    )


CCS = _said(
    "Confirmation Confidence Score (CCS)",
    "CCS equals (1 minus FalsePosProb) times DecodeConf times a SNQI weight; status aside.",
)
SNQI = _said("Signal-to-Noise Quality Indicator (SNQI)", "SNQI is SnrDb minus 0.1.")
LOOSE = _said("Lore", "A story people tell about the sky.")


def _asked(*held):
    shot = SHOT.model_copy()
    shot._document_definitions = for_questions(shot, [formulas(shot, d) for d in held])
    return shot


def test_a_formula_names_the_catalog_s_columns_it_says():
    read = formulas(SHOT, CCS)
    # status is in five tables: which one it means, nobody can tell.
    assert read.named == [("lab.signals", "FalsePosProb"), ("lab.signals", "DecodeConf")]
    assert formulas(SHOT, LOOSE).named == []
    # One read otherwise is left as it was.
    assert formulas(SHOT, CCS.model_copy(update={"usable": True})).named == []
    assert formulas(SHOT, CCS.model_copy(update={"metrics": ["m"]})).named == []
    # Kept for questions as it is; one naming nothing, not.
    # Kept for questions: a formula with its columns; one naming none, as its words.
    loose = formulas(SHOT, LOOSE)
    assert loose.read_as_words and loose.named == []
    assert [d.word for d in still_held(SHOT, [read, loose])] == [CCS.word, "Lore"]


def test_a_question_saying_its_word_by_any_form_is_given_it_and_what_it_builds_on():
    shot = _asked(CCS, SNQI, LOOSE)

    terms = document_terms(shot, "Which observatories have the highest average CCS?")

    assert [t.term for t in terms] == [CCS.word, SNQI.word]
    ccs = terms[0]
    assert "FalsePosProb" in ccs.meaning and ccs.meaning.startswith("자료 기준(미승인)")
    assert {(r.table, r.column) for r in ccs.refers} == {
        ("lab.signals", "FalsePosProb"),
        ("lab.signals", "DecodeConf"),
    }
    assert "CCS" in ccs.synonyms
    assert [t.term for t in document_terms(shot, "average Confirmation Confidence Score")] == [
        CCS.word,
        SNQI.word,
    ]
    assert [n.code for n in used_definition_notes(shot, "CCS by station")] == [
        "figure.document_definition_used",
        "figure.document_definition_used",
    ]
    assert document_terms(shot, "How many signals are there?") == []


def test_a_word_two_documents_write_otherwise_is_read_with_neither():
    other = CCS.model_copy(update={"meaning": "CCS equals DecodeConf alone.", "document_id": "d2"})
    shot = _asked(CCS, other)
    assert document_terms(shot, "average CCS") == []


def _in(segment, d):
    return d.model_copy(update={"citations": [f"document:{d.document_id}#analysis-1/{segment}"]})


WEIGHT = _said(
    "Confirmation Confidence Score",
    "The SNQI weight is 1.0 above 20 and 0.6 below; SnrDb is what is compared.",
)
SHORT = _said("Confirmation Confidence Score", "CCS equals (1 minus FalsePosProb)")


def test_what_one_passage_states_of_a_word_in_two_sentences_is_one_definition():
    whole = CCS.model_copy(
        update={"word": "Confirmation Confidence Score", "formula": "CCS = (1 - FalsePosProb) x w"}
    )
    shot = _asked(_in("segment-0", WEIGHT), _in("segment-0", whole), _in("segment-0", SHORT))

    [term] = [t for t in document_terms(shot, "average Confirmation Confidence Score")][:1]

    assert whole.meaning in term.meaning and WEIGHT.meaning in term.meaning
    assert "CCS = (1 - FalsePosProb) x w" in term.meaning
    # A sentence another holds whole is not said beside it.
    assert term.meaning.count("(1 minus FalsePosProb)") == 1
    assert {r.column for r in term.refers} == {"FalsePosProb", "DecodeConf", "SnrDb"}


def test_two_passages_of_one_document_that_write_a_word_otherwise_are_read_with_neither():
    apart = CCS.model_copy(update={"meaning": "CCS equals DecodeConf alone."})
    shot = _asked(_in("segment-0", CCS), _in("segment-7", apart))
    assert document_terms(shot, "average CCS") == []


def test_a_formula_built_on_a_word_one_passage_states_twice_is_read_with_both():
    again = _said(SNQI.word, "SNQI counts only signals whose DecodeConf is above 0.2.")
    shot = _asked(CCS, _in("segment-3", SNQI), _in("segment-3", again))

    [_, built_on] = document_terms(shot, "average CCS")

    assert SNQI.meaning in built_on.meaning and again.meaning in built_on.meaning


# Two scores of one page, both CAS: the second kept with the first's formula.
ANOTHERS = "CAS = 0.3 \\times \\text{SnrDb} + 0.7"
OWN = "$CAS = 0.5 \\times \\text{DecodeConf} + 0.5 \\times \\text{FalsePosProb}.$"
COORDINATED = _said(
    "Coordinated Activity Score",
    "CAS is 0.5 x DecodeConf + 0.5 x FalsePosProb.",
    formula=ANOTHERS,
    quotes=[OWN],
    named=[("lab.signals", c) for c in ("DecodeConf", "FalsePosProb", "SnrDb")],
    read_as_words=True,
)


def test_a_definition_kept_with_anothers_formula_is_read_with_the_one_its_document_quotes():
    [read] = read_unread(SHOT, [COORDINATED])
    assert read.formula == OWN.strip("$.") and read.read_as_words
    # Nor the column that formula named.
    assert read.named == [("lab.signals", "DecodeConf"), ("lab.signals", "FalsePosProb")]
    shot = SHOT.model_copy()
    shot._document_definitions = for_questions(shot, [read])
    [term] = document_terms(shot, "Average Coordinated Activity Score?")
    assert "DecodeConf" in term.meaning and "SnrDb" not in term.meaning


def test_a_formula_its_quote_does_not_gainsay_is_kept_as_found():
    def of(formula, *quotes, meaning=COORDINATED.meaning):
        given = {"formula": formula, "quotes": list(quotes), "meaning": meaning}
        return COORDINATED.model_copy(update=given)

    whole = OWN.strip("$.")
    for held in (
        of(whole, OWN),  # the same one, its fences and stop aside
        of(f"{whole}, where both are shares", OWN),
        of(ANOTHERS),  # nothing quoted
        of(ANOTHERS, "The score of a coordinated signal, CAS for short."),
        of(ANOTHERS, OWN.replace("CAS", "CBS")),  # another name's
        of(ANOTHERS, OWN + " " * QUOTED),  # as long as a quote is kept: it may be cut off
        of("", OWN),
    ):
        assert as_quoted(held) is held
    # Quoted in part (its words say 0.5 twice and a limit the line does not): its words alone.
    part = of(ANOTHERS, OWN, meaning=f"{COORDINATED.meaning} At most 0.9 is counted.")
    assert as_quoted(part).formula == ""


def test_a_formula_of_a_column_the_reader_may_not_read_is_not_theirs():
    read = formulas(SHOT, CCS)
    narrowed = SHOT.model_copy(
        update={
            "tables": [
                SIGNALS.model_copy(
                    update={"columns": [c for c in SIGNALS.columns if c.name != "DecodeConf"]}
                ),
                *OTHERS,
            ]
        }
    )
    assert within_view(SHOT, read)
    assert not within_view(narrowed, read)


def test_the_forms_a_word_is_said_by():
    assert word_forms("Confirmation Confidence Score (CCS)") == [
        "Confirmation Confidence Score (CCS)",
        "Confirmation Confidence Score",
        "CCS",
    ]
    assert word_forms("매출") == ["매출"]
    assert word_forms("x") == []


def _through_the_answer(spec):
    from datetime import date

    from test_query import FakeModel

    from core.analysis.athena import QueryResult
    from core.query.answer import answer

    return answer(
        "Average CCS by signal?", _asked(CCS, SNQI),
        client=FakeModel(spec), model_id="m",
        run_sql=lambda *a: QueryResult(["m0"], [["1"]], 0), today=date(2026, 12, 3),
    )  # fmt: skip


def test_the_spec_path_neither_asks_nor_approximates_a_formula_a_later_path_writes():
    asked = {
        "answerable": False,
        "clarify": {"kind": "term", "term": "CCS", "question": "What is CCS?", "options": []},
    }
    counted = {
        "answerable": True,
        "measures": [
            {"table": "lab.signals", "column": "DecodeConf", "aggregation": "avg", "label": "c"}
        ],
    }
    for spec in (asked, counted):
        found = _through_the_answer(spec)
        assert found.status != "needs_clarification"
        assert found.sql == ""  # never the spec's approximation
        [fell] = found.fallthrough
        assert (fell.shape, fell.code) == ("definition.formula", "gate.definition.formula")
        # Sent back once, told so, before the later path.
        assert "sent_back.formula_uncomputed" in [n.code for n in found.notes]
    # The writer's own refusal is its own, honoured as written: a later path answers, the
    # fall-through no gate's (2026-12-06; was refused for the formula, before it was read).
    refused = {"answerable": False, "reason": "A spec aggregates one column."}
    found = _through_the_answer(refused)
    assert found.sql == ""
    [fell] = found.fallthrough
    assert (fell.kind, fell.code) == ("not_answerable", "spec.absence_unverified")


def test_a_definition_naming_no_column_is_given_as_its_words_and_never_to_a_scoped_reader():
    cohort = _said(
        "Volatile Event Speculator",
        "A trader whose OMI is above 30% and whose SDF is above 1.0.",
    ).model_copy(update={"kind": "definition"})
    read = formulas(SHOT, cohort)
    assert read.read_as_words and read.named == []
    shot = _asked(cohort)
    [term] = document_terms(shot, "Average OMI of the Volatile Event Speculators?")
    assert term.term == cohort.word and "OMI is above 30%" in term.meaning
    # A reader kept to part of the data is given no document text it reads nothing by.
    assert not within_view(SHOT, read)


def test_a_formula_the_spec_computes_on_each_row_is_compiled_and_a_part_of_it_is_not():
    def times(left, right, op="*"):
        return {"op": op, "left": left, "right": right}

    def read(name):
        return {"column": {"table": "lab.signals", "column": name}}

    whole = times(
        times(times({"number": 1}, read("FalsePosProb"), "-"), read("DecodeConf")),
        times(read("SnrDb"), {"number": 0.1}, "-"),
    )
    measure = {"table": "lab.signals", "aggregation": "avg", "label": "CCS"}
    found = _through_the_answer(
        {"answerable": True, "measures": [{**measure, "expression": whole}]}
    )
    assert found.sql and "DecodeConf" in found.sql
    assert not any(f.shape == "definition.formula" for f in found.fallthrough)
    # A part of it (SNQI's column read by no expression) is the approximation, never compiled.
    part = times(read("FalsePosProb"), read("DecodeConf"))
    found = _through_the_answer({"answerable": True, "measures": [{**measure, "expression": part}]})
    assert found.sql == ""
    assert any(f.shape == "definition.formula" for f in found.fallthrough)


def test_initialism_keeps_its_final_letter_when_selecting_formulas():
    metric = _said("Output Range Score (ORS)", "ORS is SnrDb minus 0.1.")
    rms = _said("Run Metric Score (RMS)", "RMS is SnrDb minus 0.2.")
    ids = _said("Record identifiers (IDs)", "IDs means SignalId.")
    vendors = _said("Active vendors", "Active vendors means SnrDb.")
    rates = _said("RATES", "A rate is SnrDb.")
    stations = _said("Weather STATIONS", "Weather stations measure SnrDb.")
    exports = _said("EXPORTS", "Exports measure SnrDb.")
    view = _asked(metric, rms, ids, vendors, rates, stations, exports)

    def words(question):
        return [t.term for t in document_terms(view, question)]

    assert metric.word not in words("Show either pink or brown.")
    assert metric.word in words("Show the ORS.")
    assert metric.word in words("Show the ors.")
    assert metric.word in words("Show the Output Range Score.")
    assert rms.word not in words("Give the sample its RM value.")
    assert rms.word in words("Give the sample its rms value.")
    assert rms.word in words("Give the sample its Run Metric Score.")
    assert ids.word in words("Give every record ID.")
    assert vendors.word in words("Show the active vendor.")
    assert rates.word in words("Show the rates.")
    assert exports.word in words("Show the export.")
    assert stations.word in words("Show the weather station.")


def test_short_classification_subject_requires_a_requested_output_and_one_definition():
    category = _said(
        "Signal Quality Classification", "Three groups based on signal quality."
    ).model_copy(update={"kind": "definition", "read_as_words": True})
    question = "Categorize observations. Show station, Signal Quality."
    shot = _asked(category)
    assert [t.term for t in document_terms(shot, question)] == [category.word]
    for other in (
        "Show station, Signal Quality.",
        "Do not classify observations. Show Signal Quality.",
        "Classify stations. Exclude Signal Quality.",
        "Categorize stations. Display the Signal Quality score.",
    ):
        assert document_terms(shot, other) == []
    competitor = category.model_copy(
        update={"word": "Signal Quality Index", "meaning": "A separate index."}
    )
    assert document_terms(_asked(category, competitor), question) == []
    assert not within_view(SHOT, category)
