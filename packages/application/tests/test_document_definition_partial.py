"""A document's definition no reading wrote whole onto the catalog keeps what was read of it,
and what was not, beside its words (DocumentDefinition.partial): dropped without a word, its
owner could not tell why the word counts nothing, nor could the reading of its calculation use
what was found (2026-12-24). Synthetic tables and wording."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_document_definitions import PROJECT, analysis, document, knowledge_snapshot

from application.artifacts import InMemoryArtifactStore
from application.knowledge.document_definitions import Comparer, compared, pending
from application.knowledge.expansion_intake import ExpansionIntake
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import InMemoryExpansionRepository
from application.knowledge.identifier_store import InMemoryIdentifierRepository
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository, publish_version
from core.knowledge.definition_structure import (
    DefinedCondition,
    LeftOut,
    StructuredDefinition,
)
from core.knowledge.document_definitions import DocumentDefinition, for_questions
from core.query.definitions_read import definition_digest

VENDOR = "shop.vendor"
ACTIVE = DefinedCondition(table=VENDOR, column="active_flag", op="=", value="Y")
WORD = "Dependable supplier"
SAID = "A dependable supplier is an active one that has never been late."
LATE = LeftOut(words="that has never been late", what="condition")
REASON = LeftOut(words="they are asked first", what="remark")


def structure(mapped, *parts, conditions=(ACTIVE,), **update):
    return StructuredDefinition(
        mapped=mapped,
        unmapped=[p.words for p in parts if p.what == "condition"],
        table=VENDOR,
        aggregation="count",
        conditions=list(conditions),
        left_out=list(parts),
        **update,
    )


def read(found, word=WORD, kind="definition"):
    asked = DocumentDefinition(word=word, meaning=SAID, document_id="guide", kind=kind)
    return compared(knowledge_snapshot(), asked, Comparer(structure=lambda *_: found))


def test_what_was_read_of_a_definition_in_part_is_kept_with_what_was_not():
    held = read(structure(False, LATE))
    assert held.structure is None and not held.usable
    assert held.partial["conditions"][0]["column"] == "active_flag"
    assert held.partial["unmapped"] == ["that has never been late"]
    assert held.partial["left_out"] == [
        {"words": "that has never been late", "what": "condition", "of": ""}
    ]
    # Read whole, it is its structure, what was left out as no condition said in it.
    whole = read(structure(True, REASON))
    assert whole.usable and whole.partial is None
    assert whole.structure["left_out"][0]["words"] == "they are asked first"
    # Nothing was read of it, and nothing said of why: nothing is kept.
    assert read(None).partial is None
    assert read(StructuredDefinition(mapped=False)).partial is None


def test_a_class_of_rows_with_no_condition_written_is_not_every_row():
    """A definition saying more than its table holds, all of it called a remark."""
    every = structure(True, REASON, conditions=())
    held = read(every)
    assert held.structure is None and not held.usable and held.partial["table"] == VENDOR
    # A figure of the whole table says no more than that; a class nothing is left out of, too.
    assert read(every, "Suppliers on file", "metric").usable
    assert read(structure(True, conditions=())).usable


@pytest.fixture
def registry():
    artifacts, versions = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    publish_version(
        artifacts, versions, knowledge_snapshot(), origin="t", applied="automatic", replaces=None
    )
    found = ExpansionRegistry(InMemoryExpansionRepository(), artifacts)
    intake = ExpansionIntake(found, "observe", InMemoryIdentifierRepository(), versions)

    def publish(read):
        intake.document(
            document("guide", "Suppliers.pdf"),
            analysis("guide", ("definition", WORD, SAID)),
            comparer=Comparer(structure=lambda *_: read),
        )
        return pending(found.records, PROJECT)

    found.publish = publish
    return found


def test_a_definition_read_again_with_other_words_left_out_is_the_one_observed(registry):
    """An observation is made once: one that says otherwise is refused."""
    [held] = registry.publish(structure(False, LATE))
    assert held.read_as_words and held.partial["unmapped"] == ["that has never been late"]
    never = LeftOut(words="never been late", what="condition")
    [again] = registry.publish(structure(False, never))
    assert again.candidate_id == held.candidate_id
    assert again.partial["unmapped"] == ["never been late"]


def test_a_definition_read_whole_again_with_other_remarks_is_the_one_observed(registry):
    [held] = registry.publish(structure(True, REASON))
    asked = LeftOut(words="asked first", what="remark")
    [again] = registry.publish(structure(True, asked))
    assert again.candidate_id == held.candidate_id
    assert again.structure["left_out"][0]["words"] == "asked first"
    # It says what it said: an answer read with it is read with the same definition.
    assert definition_digest(again) == definition_digest(held)
    other = DefinedCondition(table=VENDOR, column="active_flag", op="=", value="N")
    assert definition_digest(read(structure(True, REASON))) != definition_digest(
        read(structure(True, REASON, conditions=(other,)))
    )


def test_what_was_read_in_part_reads_no_question(registry):
    """Its columns may be kept from who asks: a question is given the document's words."""
    held = registry.publish(structure(False, LATE))
    [asked] = for_questions(knowledge_snapshot(), held)
    assert asked.read_as_words and asked.partial is None
    assert definition_digest(asked) == definition_digest(held[0])
