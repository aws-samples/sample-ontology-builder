"""A project's documents may define thousands of words: what a question reads of each is not
the whole knowledge again (definition_choice, document_definitions.concept_names)."""

from datetime import UTC, datetime

import pytest

from core.knowledge import document_definitions
from core.knowledge.document_definitions import DocumentDefinition, concept_names
from core.knowledge.model import ColumnKnowledge, Concept, KnowledgeSnapshot, TableKnowledge
from core.query import definition_choice, meant_definitions
from core.query.definition_choice import document_terms, formulas_of


def snapshot(definitions: int) -> KnowledgeSnapshot:
    found = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime(2026, 12, 24, tzinfo=UTC),
        analysis_runs=[],
        tables=[
            TableKnowledge(
                id="mill.batch",
                database="mill",
                name="batch",
                source_id="s",
                columns=[ColumnKnowledge(name="kg", type="double")],
            )
        ],
        joins=[],
        code_domains=[],
        concepts=[Concept(name="batch", label="Batch", synonyms=["run"], identifiers=[])],
        metrics=[],
    )
    found._document_definitions = [
        DocumentDefinition(
            word=f"Batch yield {n}",
            meaning=f"The kg of the batches of line {n} over what was planned of them",
            document_id=f"doc-{n // 50}",
            read_as_words=True,
            named=[("mill.batch", "kg")],
        )
        for n in range(definitions)
    ]
    return found


@pytest.fixture
def built(monkeypatch):
    """How many times the concepts' names were read."""
    times: list[int] = []

    def counted(known):
        times.append(1)
        return concept_names(known)

    for module in (document_definitions, definition_choice, meant_definitions):
        monkeypatch.setattr(module, "concept_names", counted)
    return times


@pytest.mark.parametrize("ask", [document_terms, formulas_of, meant_definitions.candidates])
def test_the_concepts_names_are_read_once_not_once_for_each_definition(built, ask):
    ask(snapshot(20), "What is the run yield 7 by line?")
    few = len(built)
    built.clear()
    ask(snapshot(200), "What is the run yield 7 by line?")
    assert len(built) == few <= 6


def test_a_word_said_by_another_name_of_a_concept_is_found_among_many():
    known = snapshot(300)
    [found] = formulas_of(known, "What is the run yield 299 by line?")
    assert found.word == "Batch yield 299"
    assert [t.term for t in document_terms(known, "Show batch yield 120")] == ["Batch yield 120"]
