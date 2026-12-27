"""The one way a stored version of the knowledge is read for a person (views.view_of), and
whether anything of it is in the words of a document they may not read (views.spoken_of)."""

import ast
from dataclasses import replace
from pathlib import Path

import pytest

from application.artifacts import InMemoryArtifactStore
from application.knowledge import evidence
from application.knowledge.views import spoken_of, view_of, words_in
from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation
from core.knowledge.model import RowIdentity, TermKnowledge
from core.knowledge.wording import mark
from core.query.firewall import EVERYTHING, DataScope

from .test_document_definitions import ACTIVE, knowledge_snapshot

TABLES = frozenset({"shop.vendor", "shop.purchase", "shop.seller"})
KEPT = DataScope(tables=TABLES)
READER = DataScope(tables=TABLES, documents=frozenset({"document:policy"}))
CITED = "document:policy#analysis-1/segment-0"


@pytest.fixture
def whole():
    return knowledge_snapshot()


def kept(whole, *, ownership="document", references=(CITED,), target=f"metric:{ACTIVE.id}"):
    """The version's evidence, saying where one of its definitions was taken from, and not
    whose each of its texts is: as a release before that was kept wrote it."""
    artifacts = InMemoryArtifactStore()
    ledger = evidence.carry(None, whole)
    ledger.definitions[target] = evidence.Support(
        meaning=evidence.meanings(whole)[target], ownership=ownership, references=list(references)
    )
    artifacts.put_json(evidence.key(whole.project_id, whole.version), ledger.model_dump_json())
    return artifacts


def metrics(artifacts, whole, scope) -> list[str]:
    return [m.id for m in view_of(artifacts, whole, scope).metrics]


def test_a_definition_the_evidence_says_a_document_gave_is_its_readers(whole):
    artifacts = kept(whole)
    assert ACTIVE.id not in metrics(artifacts, whole, KEPT)
    assert ACTIVE.id in metrics(artifacts, whole, READER)
    assert spoken_of(artifacts, whole, [], KEPT) and not spoken_of(artifacts, whole, [], READER)


def test_a_definition_a_person_wrote_is_everyones_whatever_document_agrees(whole):
    artifacts = kept(whole, ownership="person")
    assert ACTIVE.id in metrics(artifacts, whole, KEPT)
    assert not spoken_of(artifacts, whole, [], KEPT)


def test_a_member_of_all_of_the_data_reads_the_version_as_it_is_and_nothing_else(whole):
    class Unread:
        def get_json(self, key):
            raise AssertionError(f"read {key}")

    assert view_of(Unread(), whole, EVERYTHING) is whole
    assert not spoken_of(Unread(), whole, [], EVERYTHING)


def test_evidence_that_cannot_be_read_is_no_leave_to_show_the_version(whole):
    artifacts = InMemoryArtifactStore()
    # None kept (a version of before it was): what each item says of itself decides.
    assert ACTIVE.id in metrics(artifacts, whole, KEPT)
    artifacts.put_json(evidence.key(whole.project_id, whole.version), "{")
    for read in (view_of, lambda *given: spoken_of(given[0], given[1], [], given[2])):
        with pytest.raises(ValueError):
            read(artifacts, whole, KEPT)


def test_what_an_item_said_once_is_not_read_with_it(whole):
    """Whose the words are that it says now; not of a sentence a person has since written over,
    nor of one that was quoted in it."""
    said, guide, memo = mark(ACTIVE.label), [["document:policy"]], [["document:memo"]]
    ledger = evidence.EvidenceLedger(
        project_id=whole.project_id,
        version=whole.version,
        words={
            f"metric:{ACTIVE.id}": {said: [*guide, *memo], mark("before"): memo, "=before": memo},
            "term:taken out": {mark("gone"): memo},
        },
    )
    artifacts = InMemoryArtifactStore()
    artifacts.put_json(evidence.key(whole.project_id, whole.version), ledger.model_dump_json())
    for scope, ways in ((EVERYTHING, [*guide, *memo]), (READER, guide)):
        assert words_in(artifacts, whole, scope) == {f"metric:{ACTIVE.id}": {said: ways}}


def test_a_definition_held_beside_the_knowledge_is_in_its_documents_words(whole):
    artifacts = InMemoryArtifactStore()
    held = [DocumentDefinition(word="Active vendor", meaning="as the policy", document_id="policy")]
    assert not spoken_of(artifacts, whole, [], KEPT)
    assert spoken_of(artifacts, whole, held, KEPT)
    assert not spoken_of(artifacts, whole, held, READER)


@pytest.mark.parametrize("is_adopted", [False, True])
def test_what_is_computed_of_a_definition_is_in_the_words_of_whose_rule_it_carries_out(
    whole, is_adopted
):
    """An answer made with more documents than its reader has is not theirs where what it was
    computed by is another's, though that one defines nothing."""
    d = DocumentDefinition(word="Active vendor", meaning="as the policy", document_id="policy")
    for taken, is_spoken in (["manual"], True), ([], False):
        read = ReadCalculation(held={"kind": "-"}, taken_from=taken)
        computed = d.model_copy(update={"calculation": read})
        held, known = [computed], whole
        if is_adopted:
            term = TermKnowledge(
                term=d.word,
                meaning=d.meaning,
                source="document:policy",
                added_by="u",
                added_at=whole.created_at,
                document_definition=computed.model_dump(mode="json"),
            )
            held, known = [], whole.model_copy(update={"terms": [*whole.terms, term]})
        assert spoken_of(InMemoryArtifactStore(), known, held, READER) == is_spoken
        both = DataScope(tables=TABLES, documents=READER.documents | {"document:manual"})
        assert not spoken_of(InMemoryArtifactStore(), known, held, both)


def test_who_a_row_is_by_an_identifier_kept_from_them_is_for_their_questions_alone(whole):
    """A question of theirs is held to it (some rows of the column say no one: nothing is counted
    by it), and nothing they are shown says there is something they may not see."""
    said = [
        RowIdentity(column="vendor_id", marker="-", instead="card"),
        RowIdentity(column="card", marker="-", instead="vendor_id"),
        RowIdentity(column="vendor_id", marker="0", instead="active_flag"),
    ]
    vendor = whole.tables[0].model_copy(update={"row_identities": said})
    known = whole.model_copy(update={"tables": [vendor, *whole.tables[1:]]})
    scope = replace(KEPT, denied_columns=frozenset({"shop.vendor.card"}))

    def identities(**how):
        view = view_of(InMemoryArtifactStore(), known, scope, **how)
        return view.table("shop.vendor").row_identities

    assert identities() == said[2:]
    assert identities(asking=True) == [said[0].model_copy(update={"instead": ""}), said[2]]


def test_the_knowledge_is_cut_to_a_person_in_one_place():
    """A path that cut it itself (firewall.visible) would leave out what the version's
    evidence says of the documents: only view_of does, and a confirmed case's reading,
    which is handed view_of (question_runner) and says `visible` as its default."""
    root = Path(__file__).parents[2]
    named = set()
    for path in [*root.glob("application/**/*.py"), *root.glob("apps/*/src/**/*.py")]:
        if "tests" in path.parts:
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            imported = (
                isinstance(node, ast.ImportFrom)
                and node.module == "core.query.firewall"
                and any(alias.name == "visible" for alias in node.names)
            )
            if imported or (
                isinstance(node, ast.Attribute)
                and node.attr == "visible"
                and getattr(node.value, "id", "") == "firewall"
            ):
                named.add(path.relative_to(root).as_posix())
    assert named == {
        "application/knowledge/views.py",
        "application/questions/verified_examples.py",
    }
