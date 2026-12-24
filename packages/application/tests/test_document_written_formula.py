"""A document's formula as its segment writes it (DocumentStatement.formula), carried to its
definition (definitions_of) and to what a question reads (pending), never to what was
observed: the same definition read by an analysis before it is the same candidate
(2026-12-08 audit, the Volatility-Adjusted Spread). Synthetic tables only."""

from datetime import UTC, datetime
from typing import Any

import pytest

from application.artifacts import InMemoryArtifactStore
from application.knowledge.document_definitions import (
    MOST_DEFINITIONS,
    MOST_RULES,
    Comparer,
    definitions_of,
    pending,
    registered_first,
)
from application.knowledge.expansion_intake import ExpansionIntake
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import InMemoryExpansionRepository
from application.knowledge.identifier_store import InMemoryIdentifierRepository
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository, publish_version
from core.documents.model import Document, DocumentAnalysis, DocumentStatement, Evidence
from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge

NOW = datetime(2026, 12, 8, tzinfo=UTC)
COMPARER = Comparer(structure=lambda _snapshot, _tables, _word, _meaning: None)


def knowledge() -> KnowledgeSnapshot:
    return KnowledgeSnapshot(
        project_id="p", version=1, created_at=NOW, analysis_runs=[], joins=[],
        code_domains=[], concepts=[], metrics=[],
        tables=[
            TableKnowledge(
                id="t_payment", database="club", name="payment", label="payment",
                source_id="s",
                columns=[ColumnKnowledge(name=c, type="double") for c in ("tax", "amount")],
            )
        ],
    )  # fmt: skip


WORD = "Adjusted Tax"
MEANING = "Adjusted Tax is tax divided by amount times 0.1."
FORMULA = "Adjusted Tax = \\frac{tax}{amount \\times 0.1}"
DOCUMENT = Document(
    id="guide", project_id="p", name="guide.txt", media_type="text/plain",
    uploaded_by="alice", uploaded_at=NOW, status="analyzed", analysis_version=1,
    sha256="g" * 64,
)  # fmt: skip


def _analysis(version: int, formula: str) -> DocumentAnalysis:
    return DocumentAnalysis(
        project_id="p", document_id="guide", version=version, created_at=NOW,
        model="synthetic", prompt_version="1", knowledge_version=1,
        statements=[
            DocumentStatement(
                id="s0", kind="metric", term=WORD, text=MEANING, formula=formula,
                evidence=Evidence(segment=0, quote=MEANING, start=0, end=len(MEANING)),
            ),
            DocumentStatement(
                id="s1", kind="metric", term=WORD, text=MEANING,
                evidence=Evidence(segment=1, quote=MEANING, start=0, end=len(MEANING)),
            ),
        ],
    )  # fmt: skip


def test_the_definition_holds_the_formula_any_of_its_statements_wrote():
    [held] = definitions_of(DOCUMENT, _analysis(1, FORMULA))
    assert held.formula == FORMULA and held.meaning == MEANING
    [none] = definitions_of(DOCUMENT, _analysis(1, ""))
    assert none.formula == ""


def test_a_question_reads_the_formula_and_an_analysis_before_it_observed_the_same():
    artifacts, versions = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    publish_version(
        artifacts, versions, knowledge(), origin="t", applied="automatic", replaces=None
    )
    registry = ExpansionRegistry(InMemoryExpansionRepository(), artifacts)
    intake = ExpansionIntake(registry, "observe", InMemoryIdentifierRepository(), versions)
    intake.document(DOCUMENT, _analysis(1, ""), comparer=COMPARER)
    [before] = pending(registry.records, "p")
    assert before.formula == ""
    intake.document(DOCUMENT, _analysis(2, FORMULA), comparer=COMPARER)
    [after] = pending(registry.records, "p")
    # The analysis after observed the same definition (its original holds no formula): the
    # same candidate, its formula read now.
    assert after.candidate_id == before.candidate_id
    assert after.formula == FORMULA
    assert after.named == [(knowledge().tables[0].id, "tax"), (knowledge().tables[0].id, "amount")]


def test_a_definition_registered_before_takes_its_formula_once_and_nothing_else():
    from application.knowledge.document_definitions import with_formulas
    from core.documents.extract import with_written_formulas
    from core.documents.model import Segment

    artifacts, versions = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    publish_version(
        artifacts, versions, knowledge(), origin="t", applied="automatic", replaces=None
    )
    registry = ExpansionRegistry(InMemoryExpansionRepository(), artifacts)
    intake = ExpansionIntake(registry, "observe", InMemoryIdentifierRepository(), versions)
    analysis = _analysis(1, "")
    intake.document(DOCUMENT, analysis, comparer=COMPARER)
    [before] = pending(registry.records, "p")
    # A reading of the older prose cannot be reused once the source formula is found.
    from application.knowledge.document_definitions import _keep_pending
    from core.knowledge.document_definitions import ReadCalculation

    _keep_pending(
        registry.records,
        "p",
        before.model_copy(update={"calculation": ReadCalculation(held={"id": "obsolete"})}),
    )
    assert pending(registry.records, "p")[0].calculation is not None
    # The segments as analysed: the first writes the formula on a line of its own.
    texts = {0: f"{MEANING}\n{FORMULA}, where tax is the levy.\n", 1: MEANING}
    statements = with_written_formulas(
        analysis.statements,
        lambda i: Segment(index=i, kind="section", text=texts[i]) if i in texts else None,
    )
    assert [s.formula for s in statements] == [f"{FORMULA}, where tax is the levy.", ""]
    assert with_formulas(registry.records, DOCUMENT, statements, knowledge()) == 1
    [after] = pending(registry.records, "p")
    assert after.formula == f"{FORMULA}, where tax is the levy."
    assert after.model_dump(exclude={"formula"}) == before.model_dump(exclude={"formula"})
    # Carried once: run again, nothing is written.
    assert with_formulas(registry.records, DOCUMENT, statements, knowledge()) == 0


def test_counted_first_nothing_is_written_and_what_is_due_is_said():
    from application.knowledge.document_definitions import with_formulas

    artifacts, versions = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    publish_version(
        artifacts, versions, knowledge(), origin="t", applied="automatic", replaces=None
    )
    registry = ExpansionRegistry(InMemoryExpansionRepository(), artifacts)
    intake = ExpansionIntake(registry, "observe", InMemoryIdentifierRepository(), versions)
    intake.document(DOCUMENT, _analysis(1, ""), comparer=COMPARER)
    statements = _analysis(1, FORMULA).statements
    assert with_formulas(registry.records, DOCUMENT, statements, None, apply=False) == 1
    [still] = pending(registry.records, "p")
    assert still.formula == ""
    assert with_formulas(registry.records, DOCUMENT, statements, knowledge()) == 1
    assert with_formulas(registry.records, DOCUMENT, statements, None, apply=False) == 0


def _defined(word_: str, meaning: str, kind: str = "definition", formula: str = "") -> Any:
    return DocumentDefinition(
        word=word_, meaning=meaning, kind=kind, document_id="guide", formula=formula
    )


def test_formulas_registered_first_and_an_alias_left() -> None:
    """Past the hundredth, a document's formulas were never registered (2026-12-08 audit):
    formulas first, then metrics; the short form of a word said with the same formula is
    its alias, left; each left with why."""
    columns = [_defined(f"column {i}", f"column {i} is a value.") for i in range(MOST_DEFINITIONS)]
    long = _defined("Mesh Ratio (MR)", "MR is faces over verts.", "metric", "MR = faces / verts")
    alias = _defined("MR", "MR: faces over verts.", "metric", "MR = faces / verts")
    other = _defined("MR", "MR is the monthly rent.")
    metric = _defined("Spend", "Spend is the money paid.", "metric")
    kept, left = registered_first([*columns, long, alias, other, metric])
    assert kept[:3] == [long, metric, columns[0]]
    assert len(kept) == MOST_DEFINITIONS
    whys = {(d.word, d.meaning): why for d, why in left}
    assert whys == {
        ("MR", "MR: faces over verts."): "alias_of:Mesh Ratio (MR)",
        # Another meaning of the short form is not an alias: of the rest, past the limit.
        ("MR", "MR is the monthly rent."): "capped",
        ("column 98", "column 98 is a value."): "capped",
        ("column 99", "column 99 is a value."): "capped",
    }


def test_a_code_table_after_many_rules_is_registered() -> None:
    """A handbook's rules of no word were counted in its order, and the code table on its last
    page was left (2026-12-24: 163 rules before it): its lists come before the other words,
    those before the rules, counted apart."""
    rules = [_defined("", f"Rule {i} holds.") for i in range(MOST_DEFINITIONS + 20)]
    word = _defined("Standby", "Standby is a machine waiting for a customer.")
    states = _defined("Evening state", "The evening state is R (rented) or W (waiting).")
    states.items = ["R", "W"]
    metric = _defined("Use", "Use is rented days over the days it could be.", "metric")
    kept, left = registered_first([*rules, word, states, metric])
    assert kept[:3] == [metric, states, word]
    assert kept[3:] == rules[:MOST_RULES]
    assert left == [(d, "capped") for d in rules[MOST_RULES:]]


@pytest.mark.parametrize("words", [MOST_DEFINITIONS - 1, MOST_DEFINITIONS, MOST_DEFINITIONS + 40])
def test_the_rules_of_a_long_glossary_are_registered_beside_its_words(words: int) -> None:
    """Of a glossary of a hundred words no rule was read, nor kept where an analysis before
    had registered it: each has room of its own, those first said kept."""
    rules = [_defined("", f"Rule {i} holds.") for i in range(5)]
    terms = [_defined(f"term {i}", f"term {i} is a value.") for i in range(words)]
    kept, left = registered_first([*rules, *terms])
    assert [d for d in kept if not d.word] == rules
    assert [d for d in kept if d.word] == terms[:MOST_DEFINITIONS]
    assert left == [(d, "capped") for d in terms[MOST_DEFINITIONS:]]


@pytest.mark.parametrize("many", [MOST_RULES - 1, MOST_RULES + 5])
def test_the_rules_a_document_names_take_no_room_of_the_others(many: int) -> None:
    """Read first and in one room with the others, a handbook's rules under headings left none
    for those said in its sentences (2026-12-24: 26 rules of nine documents)."""
    named = [_defined("", f"Case {i} is approved by the manager.") for i in range(many)]
    for i, rule in enumerate(named):
        rule._ruled = f"Approval {i}"
    others = [_defined("", f"Rule {i} holds.") for i in range(many)]
    word = _defined("Standby", "Standby is a machine waiting for a customer.")
    # Said by turns, as a document writes them.
    each = [rule for pair in zip(others, named, strict=True) for rule in pair]
    kept, left = registered_first([*each, word])
    assert kept == [word, *named[:MOST_RULES], *others[:MOST_RULES]]
    assert left == [(d, "capped") for d in [*named[MOST_RULES:], *others[MOST_RULES:]]]


def test_what_an_analysis_no_longer_holds_is_taken_off_past_the_first_hundred() -> None:
    from application.knowledge.document_definitions import PENDING, _prune_pending

    records = InMemoryExpansionRepository()
    keys = [f"{PENDING}guide#candidate-{i:03d}" for i in range(130)]
    for key in keys:
        records.transact("p", {key: None}, {key: {"definition": {}}})
    other = f"{PENDING}manual#candidate-001"
    records.transact("p", {other: None}, {other: {"definition": {}}})
    document = Document(
        id="guide", project_id="p", name="guide.md", media_type="text/markdown",
        uploaded_by="editor", uploaded_at=NOW,
    )  # fmt: skip
    _prune_pending(records, document, {"candidate-004", "candidate-125"})
    left, _ = records.page("p", PENDING, 200)
    assert [row.key for row in left] == [keys[4], keys[125], other]
