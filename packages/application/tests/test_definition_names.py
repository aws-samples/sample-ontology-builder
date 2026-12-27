"""The other names a document gives its words, as a project's registry keeps them
(application/knowledge/document_definitions): those the analysis read beside a statement and those
the readings of its calculation found, whether they held anything or not. A question is read with
them, a person who adopts the definition adopts them, and they are no part of what was observed: an
analysis before they were read observed the same definition. Synthetic tables and words only."""

from datetime import UTC, datetime

from application.artifacts import InMemoryArtifactStore
from application.knowledge import document_definitions
from application.knowledge.document_definitions import (
    CONTEXT,
    PENDING,
    Comparer,
    _context,
    adopted_term,
    definitions_of,
    held_of,
    one_per_structure,
    pending,
)
from application.knowledge.expansion_intake import ExpansionIntake
from application.knowledge.expansion_models import Candidate, ReviewCase
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import InMemoryExpansionRepository
from application.knowledge.identifier_store import InMemoryIdentifierRepository
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository, publish_version
from core.documents.model import (
    Document,
    DocumentAnalysis,
    DocumentStatement,
    Evidence,
    StatementShape,
)
from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation
from core.knowledge.model import (
    ColumnKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
    TermKnowledge,
)

NOW = datetime(2026, 12, 28, tzinfo=UTC)
WORD, MEANING = "Net dues", "Net dues are the dues less what was waived."
DOCUMENT = Document(
    id="guide", project_id="p", name="guide.txt", media_type="text/plain",
    uploaded_by="alice", uploaded_at=NOW, status="analyzed", analysis_version=1,
    sha256="g" * 64,
)  # fmt: skip


def knowledge() -> KnowledgeSnapshot:
    return KnowledgeSnapshot(
        project_id="p", version=1, created_at=NOW, analysis_runs=[], joins=[],
        code_domains=[], concepts=[],
        metrics=[
            MetricKnowledge(
                id="dues", name="dues", label="Dues", table="t_member", aggregation="sum",
                target_column="dues", time_column=None,
            )
        ],
        tables=[
            TableKnowledge(
                id="t_member", database="club", name="member", label="member", source_id="s",
                columns=[ColumnKnowledge(name=c, type="double") for c in ("dues", "waived")],
            )
        ],
    )  # fmt: skip


def analysis(version: int, *names: list[str]) -> DocumentAnalysis:
    """One sentence, said once for each of `names`, with the names read beside it there."""
    return DocumentAnalysis(
        project_id="p", document_id="guide", version=version, created_at=NOW,
        model="synthetic", prompt_version="1", knowledge_version=1,
        statements=[
            DocumentStatement(
                id=f"s{n}", kind="metric", term=WORD, text=MEANING,
                shape=StatementShape(negated=False, synonyms=said),
                evidence=Evidence(segment=n, quote=MEANING, start=0, end=len(MEANING)),
            )
            for n, said in enumerate(names)
        ],
    )  # fmt: skip


def defined(**extra) -> DocumentDefinition:
    of = {"word": WORD, "meaning": MEANING, "document_id": "guide", "candidate_id": "c1"}
    return DocumentDefinition(**of | extra)


def test_a_definition_has_the_names_read_beside_each_place_it_is_said():
    [held] = definitions_of(DOCUMENT, analysis(1, ["clear dues"], [], ["clear dues", "the net"]))
    assert held.also_called == ["clear dues", "the net"]
    [plain] = definitions_of(DOCUMENT, analysis(1, [], []))
    assert "also_called" not in plain.model_dump()
    # So has one said twice in other words, read as one structure.
    counted = {"mapped": True, "table": "t_member", "aggregation": "count"}
    twice = [
        defined(structure=counted, also_called=names) for names in (["clear dues"], ["the net"])
    ]
    [one] = one_per_structure(knowledge(), twice)
    assert one.also_called == ["clear dues", "the net"]


def test_the_names_are_no_part_of_what_was_observed(monkeypatch):
    artifacts, versions = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    publish_version(
        artifacts, versions, knowledge(), origin="t", applied="automatic", replaces=None
    )
    registry = ExpansionRegistry(InMemoryExpansionRepository(), artifacts)
    intake = ExpansionIntake(registry, "observe", InMemoryIdentifierRepository(), versions)
    comparer = Comparer(structure=lambda *_: None)
    intake.document(DOCUMENT, analysis(1, []), comparer=comparer)
    [before] = pending(registry.records, "p")
    intake.document(DOCUMENT, analysis(2, ["clear dues"]), comparer=comparer)
    [after] = pending(registry.records, "p")
    assert after.candidate_id == before.candidate_id
    # Read once, by the analysis alone, it is no name of it yet.
    assert after.also_called == []
    row = registry.records.get("p", f"{PENDING}guide#{after.candidate_id}")
    assert row.data["definition"]["also_called"] == ["clear dues"]
    # An analysis a release before registered is registered again as it was: what is observed
    # twice in other words is refused.
    named = analysis(3, ["clear dues"])
    with monkeypatch.context() as earlier:
        earlier.setattr(
            document_definitions,
            "definitions_of",
            lambda *of: [d.model_copy(update={"also_called": []}) for d in definitions_of(*of)],
        )
        intake.document(DOCUMENT, named, comparer=comparer)
    intake.document(DOCUMENT, named, comparer=comparer)
    assert [d.candidate_id for d in pending(registry.records, "p")] == [before.candidate_id]


def put(records: InMemoryExpansionRepository, **rows: dict) -> None:
    keys = {key.replace("__", "#"): row for key, row in rows.items()}
    records.transact("p", dict.fromkeys(keys), keys)


def test_a_name_found_by_a_reading_that_held_nothing_is_read_with_the_words():
    """The reading itself is kept beside the row, outside the definition, and given to no
    question; the name it found is its document's all the same."""
    records = InMemoryExpansionRepository()
    names = {"clear dues": 1, "the net": 1, "old dues": 0}
    unheld = ReadCalculation(why="open", also_called=names)
    d = defined(also_called=["clear dues", "old dues"])
    note = {"definition": d.model_dump(mode="json")}
    note["calculation_diagnostic"] = unheld.model_dump(mode="json")
    put(records, CANDIDATE__c1={"status": "open"}, **{f"{PENDING}guide__c1": note})
    [found] = pending(records, "p")
    assert (found.also_called, found.calculation) == (["clear dues"], None)
    # So of one on a card, beside what stands against it.
    carded = defined(candidate_id="c2", metrics=["dues"], calculation=unheld,
                     document_id="memo", also_called=["the net"])  # fmt: skip
    case = ReviewCase(
        id="case", project_id="p", target_key="term/dues", kind="term", target=WORD, scope={},
        question="", state="prepared", created_at=NOW, updated_at=NOW,
    )  # fmt: skip
    put(records, CANDIDATE__c2={"status": "open"}, CASE__case=case.model_dump(mode="json"))
    put(records, **{f"{CONTEXT}case": _context(knowledge(), "case", [carded])})
    found = {d.candidate_id: d.also_called for d in pending(records, "p")}
    assert found == {"c1": ["clear dues"], "c2": ["the net"]}


CANDIDATE = Candidate(
    id="c1", project_id="p", case_id="case", kind="term", target=WORD, scope={}, label=WORD,
    canonical_key="k", payload_key="k", created_at=NOW, updated_at=NOW,
)  # fmt: skip
TERM = TermKnowledge(
    term=WORD, meaning=MEANING, source="document:guide", added_by="alice", added_at=NOW
)


def test_who_adopts_a_definition_adopts_its_names():
    records = InMemoryExpansionRepository()
    names = {"clear dues": 1, "the net": 1}
    unheld = ReadCalculation(why="open", also_called=names)
    formula = "Net dues = dues - waived"
    # One the analysis alone found is no name of it here either.
    d = defined(also_called=["clear dues", "old dues"], formula=formula)
    note = {"definition": d.model_dump(mode="json")}
    note["calculation_diagnostic"] = unheld.model_dump(mode="json")
    put(records, **{f"{PENDING}guide__c1": note})
    held = held_of(records, "p", CANDIDATE)
    assert held.also_called == ["clear dues"] and held.calculation is None
    term = adopted_term(knowledge(), held, TERM)
    assert term.document_definition["also_called"] == ["clear dues"] and term.synonyms == []
    # One read as a structure of the catalog too.
    counted = {"mapped": True, "table": "t_member", "aggregation": "count"}
    whole = held.model_copy(update={"structure": counted})
    term = adopted_term(knowledge(), whole, TERM)
    assert term.document_definition["also_called"] == ["clear dues"] and term.synonyms == []
    # And one whose card it is on.
    read = d.model_copy(update={"calculation": unheld, "metrics": ["dues"]})
    put(records, **{f"{CONTEXT}case": _context(knowledge(), "case", [read])})
    assert held_of(records, "p", CANDIDATE).also_called == ["clear dues"]
