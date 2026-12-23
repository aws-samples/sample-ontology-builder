"""What an owner declined of the documents' definitions, listed for what a question is given
of its documents (application/knowledge/declined_definitions.py)."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_document_definitions import COMPARER, PROJECT, analysis, document, knowledge_snapshot

from application.artifacts import InMemoryArtifactStore
from application.knowledge.declined_definitions import DeclinedDefinitions
from application.knowledge.expansion_intake import ExpansionIntake
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import InMemoryExpansionRepository
from application.knowledge.identifier_store import InMemoryIdentifierRepository
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository, publish_version

KEY = "A key account is a vendor whose active_flag is Y."
OPEN = "An open vendor is one whose active_flag is not N."


@pytest.fixture
def registered() -> InMemoryExpansionRepository:
    artifacts, knowledge = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    publish_version(
        artifacts, knowledge, knowledge_snapshot(), origin="test", applied="automatic",
        replaces=None,
    )  # fmt: skip
    registry = ExpansionRegistry(InMemoryExpansionRepository(), artifacts)
    intake = ExpansionIntake(
        registry, identifiers=InMemoryIdentifierRepository(), knowledge=knowledge
    )
    read = analysis("doc", ("definition", "Key  account", KEY), ("definition", "Open vendor", OPEN))
    intake.document(document("doc", "Handbook.md"), read, comparer=COMPARER)
    return registry.records


def _set(records: InMemoryExpansionRepository, label: str, status: str) -> None:
    [row] = [
        r
        for r in records.page(PROJECT, "CANDIDATE#")[0]
        if r.data["label"].casefold() == label.casefold()
    ]
    records.transact(PROJECT, {row.key: row.revision}, {row.key: row.data | {"status": status}})


@pytest.mark.parametrize("status", ["rejected", "separate"])
def test_a_definition_declined_is_listed_by_its_word_and_its_words(registered, status):
    declined = DeclinedDefinitions(registered)
    assert declined(PROJECT) == frozenset()
    _set(registered, "Key account", status)
    assert declined(PROJECT) == {("doc", "key account"), ("doc", KEY.casefold())}
    # Open again, or adopted, it is the project's.
    for held in ("open", "adopted"):
        _set(registered, "Key account", held)
        assert declined(PROJECT) == frozenset()


def test_they_are_read_again_only_as_the_registry_is_written(registered):
    _set(registered, "Open vendor", "rejected")
    read = []
    page = registered.page
    registered.page = lambda *a, **k: read.append(a) or page(*a, **k)
    declined = DeclinedDefinitions(registered)
    first = declined(PROJECT)
    count = len(read)
    assert first and count and declined(PROJECT) == first and len(read) == count
    _set(registered, "Key account", "rejected")
    assert len(declined(PROJECT)) == 4 and declined("another") == frozenset()
