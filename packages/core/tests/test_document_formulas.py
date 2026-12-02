"""A document's formula over the catalog's columns ("CCS equals (1 minus FalsePosProb)
times DecodeConf"), read by no structure and of no figure of the data: a question saying
its word, by any form ("CCS"), is given the document's words and the columns they name,
and the formulas those words build on; the SQL path writes it (2026-12-02, BIRD-Interact:
every formula of the knowledge base was asked back as unknown)."""

from test_query_semantics import column, snapshot, table

from core.knowledge.document_definitions import (
    DocumentDefinition,
    for_questions,
    formulas,
    still_held,
    within_view,
)
from core.query.definition_choice import (
    document_terms,
    needs_another_path,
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
    assert [d.word for d in still_held(SHOT, [read, formulas(SHOT, LOOSE)])] == [CCS.word]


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
    assert needs_another_path(shot, "average Confirmation Confidence Score per station")
    assert [n.code for n in used_definition_notes(shot, "CCS by station")] == [
        "figure.document_definition_used",
        "figure.document_definition_used",
    ]
    assert document_terms(shot, "How many signals are there?") == []
    assert not needs_another_path(shot, "How many signals are there?")


def test_a_word_two_documents_write_otherwise_is_read_with_neither():
    other = CCS.model_copy(update={"meaning": "CCS equals DecodeConf alone.", "document_id": "d2"})
    shot = _asked(CCS, other)
    assert document_terms(shot, "average CCS") == []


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
