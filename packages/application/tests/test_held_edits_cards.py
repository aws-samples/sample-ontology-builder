"""A person's edit the source changed under becomes a decision card of the review registry
once (application/knowledge/held_edits): written by the analysis that found it, never
twice, shown while the knowledge still shows it, and decided by adopting its change or
rejecting it."""

from datetime import UTC, datetime

import pytest

from application.artifacts import InMemoryArtifactStore
from application.knowledge.expansion_decisions import ExpansionDecisions
from application.knowledge.expansion_intake import ExpansionIntake
from application.knowledge.expansion_models import ReviewCase, ReviewedCandidate
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import InMemoryExpansionRepository
from application.knowledge.held_edits import CONTEXT, MARK, shown
from application.knowledge.identifier_store import InMemoryIdentifierRepository
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository, publish_version
from core.knowledge.edit import ColumnUpdate, TermAdd, apply_changes, recorded, replay
from core.knowledge.held_edits import held_edits
from core.knowledge.merge import replace_source
from core.knowledge.model import (
    ColumnKnowledge,
    KnowledgeSnapshot,
    TableKnowledge,
    TermKnowledge,
    TermRef,
)


def snapshot(version, description="코드", values=("_", "NA", "A")):
    return KnowledgeSnapshot(
        project_id="p",
        version=version,
        created_at=datetime(2026, 12, 2, tzinfo=UTC),
        analysis_runs=[],
        tables=[
            TableKnowledge(
                id="d.branch",
                source_id="s",
                database="d",
                name="branch",
                label="지점",
                rows=12,  # fewer than one sample: read whole
                columns=[
                    ColumnKnowledge(
                        name="code",
                        type="string",
                        values=list(values),
                        source_description=description,
                    )
                ],
            )
        ],
        joins=[],
        metrics=[],
        concepts=[],
        code_domains=[],
    )


def term():
    return TermKnowledge(
        term="운영 지점",
        meaning="운영 중인 지점",
        refers=[TermRef(table="d.branch", column="code", values=["NA", "A"])],
        source="person",
        added_by="alice",
        added_at=datetime(2026, 12, 1, tzinfo=UTC),
    )


def published(declined=False):
    """v1 with a person's no-value decision (and with `declined` another on the column)
    and term, then v2: a re-analysis of source s whose column now reads otherwise (its
    source description and values)."""
    artifacts, knowledge = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    edits = [ColumnUpdate(table="d.branch", column="code", no_value_marker="_")]
    if declined:
        edits.append(ColumnUpdate(table="d.branch", column="code", declined_no_value_marker="A"))
    first = recorded(snapshot(1), [*edits, TermAdd(term=term())])
    publish_version(artifacts, knowledge, first, origin="t", applied="approved", replaces=None)
    fresh = snapshot(2, description="코드: _ = 본점", values=("_", "A"))
    second, _ = replay(replace_source(first, fresh, "s"))
    second = second.model_copy(update={"version": 2})
    publish_version(artifacts, knowledge, second, origin="run", applied="approved", replaces=1)
    registry = ExpansionRegistry(InMemoryExpansionRepository(), artifacts)
    registry.records.knowledge_version = knowledge.pointer
    intake = ExpansionIntake(registry, "observe", InMemoryIdentifierRepository(), knowledge)
    return registry, intake, second


def contexts(registry):
    rows, _ = registry.records.page("p", CONTEXT, 100, "")
    return {row.key: row.data for row in rows if row.data.get("held_edits")}


def test_each_held_edit_is_a_card_said_in_korean_its_columns_decisions_one():
    registry, intake, second = published(declined=True)
    registered, left = intake.register_analysis(second, "run", "s")
    assert left == 0
    cards = {
        frozenset(h["code"] for h in card["held_edits"]): card
        for card in contexts(registry).values()
    }
    assert set(cards) == {frozenset({"no_value.basis_changed"}), frozenset({"values.gone"})}
    decided = cards[frozenset({"no_value.basis_changed"})]
    # The column's two decisions the source moved under: one card, two alternatives.
    assert len(decided["held_edits"]) == 2
    need = decided["need"]
    assert decided["disposition"] == "decision"
    # Kept by the registry's table ids, as its other candidates are.
    table = intake.identifiers.table("p", "s", "d", "branch").id
    assert need["members"] == [f"{table}.code"]
    assert "지점.code" in need["question"] and "외 1건" in need["question"]
    assert "'코드' → '코드: _ = 본점'" in need["reason"]
    assert any("그대로 다시 적용" in a for a in need["alternatives"])
    assert any("버리기" in a for a in need["alternatives"])
    gone = cards[frozenset({"values.gone"})]["need"]
    assert "'운영 지점'" in gone["question"] and "'NA'" in gone["question"]
    assert all(shown(second, card) for card in cards.values())
    # Its candidates are the changes a person adopts, in a case of the column alone.
    [case_id] = [k.removeprefix(CONTEXT) for k, v in contexts(registry).items() if v == decided]
    case = ReviewCase.model_validate(registry.records.get("p", "CASE#" + case_id).data)
    assert case.scope == {"table": table, "column": "code", "edit": "held"}
    assert sorted(registry.candidate("p", c).kind for c in registered) == [
        "column.update",
        "column.update",
        "term",
    ]


def test_analysing_again_writes_no_card_twice():
    registry, intake, second = published()
    first, _ = intake.register_analysis(second, "run", "s")
    assert len(first) == 2
    before = contexts(registry)
    supports = {c: registry.candidate("p", c).support_revision for c in first}
    # The same run resumed, and the next run finding the same: nothing written again.
    for run in ("run", "run-2"):
        again, left = intake.register_analysis(second, run, "s")
        assert left == 0 and again == []
    assert contexts(registry) == before
    assert {c: registry.candidate("p", c).support_revision for c in first} == supports
    marks, _ = registry.records.page("p", MARK, 100, "")
    assert len(marks) == 2


def test_adopting_a_cards_change_settles_it_and_a_rejected_one_is_not_asked_again():
    registry, intake, second = published()
    registered, _ = intake.register_analysis(second, "run", "s")
    decisions = ExpansionDecisions(registry, intake.identifiers)
    by_kind = {registry.candidate("p", c).kind: registry.candidate("p", c) for c in registered}

    def decide(candidate, action, knowledge):
        case = ReviewCase.model_validate(
            registry.records.get("p", "CASE#" + candidate.case_id).data
        )
        chosen = ReviewedCandidate(
            id=candidate.id,
            semantic_revision=candidate.semantic_revision,
            support_revision=candidate.support_revision,
        )
        decision = decisions.prepare(
            "p", candidate.case_id, case.revision, [chosen], action, "검토함", "alice",
            f"{action}-{candidate.id}", knowledge, 0,
        )  # fmt: skip
        return [c for prepared in decisions.changes("p", decision.id) for c in prepared.changes]

    cards = {
        next(iter({h["code"] for h in card["held_edits"]})): card
        for card in contexts(registry).values()
    }
    # A person's own edit, restated, is adopted as the partial edit it is: applied again.
    after = recorded(second, decide(by_kind["column.update"], "adopt", second))
    assert after.table("d.branch").columns[0].no_value_marker == "_"
    assert not shown(after, cards["no_value.basis_changed"])
    # The term's values are still gone: its card stays until that is decided too.
    assert shown(after, cards["values.gone"])
    # Rejected, the term is kept as it is (applied again as it was) and not asked again.
    assert decide(by_kind["term"], "reject", after) == []
    case = registry.records.get("p", "CASE#" + by_kind["term"].case_id).data
    assert case["state"] == "resolved"
    assert intake.register_analysis(second, "run-2", "s") == ([], 0)
    # Analysed again over what was decided: the decision is no longer held.
    again = replay(replace_source(after, snapshot(3, "코드: _ = 본점", ("_", "A")), "s"))[0]
    assert [h.code for h in held_edits(again, after, "s")] == []


def test_adopting_the_term_cards_change_drops_the_values_gone():
    registry, intake, second = published()
    registered, _ = intake.register_analysis(second, "run", "s")
    [term_id] = [c for c in registered if registry.candidate("p", c).kind == "term"]
    candidate = registry.candidate("p", term_id)
    case = ReviewCase.model_validate(registry.records.get("p", "CASE#" + candidate.case_id).data)
    decisions = ExpansionDecisions(registry, intake.identifiers)
    chosen = ReviewedCandidate(
        id=candidate.id,
        semantic_revision=candidate.semantic_revision,
        support_revision=candidate.support_revision,
    )
    decision = decisions.prepare(
        "p", candidate.case_id, case.revision, [chosen], "adopt", "값이 사라짐", "alice",
        "adopt-term", second, 0,
    )  # fmt: skip
    [prepared] = decisions.changes("p", decision.id)
    dropped = apply_changes(second, prepared.changes)
    [ref] = next(t for t in dropped.terms if t.term == "운영 지점").refers
    assert (ref.table, ref.values) == ("d.branch", ["A"])
    card = next(
        c for c in contexts(registry).values() if c["held_edits"][0]["code"] == "values.gone"
    )
    assert shown(second, card) and not shown(dropped, card)


def test_a_card_adopted_after_its_term_was_edited_is_refused_not_written_back():
    """The card's copy of the term was made at analysis; a person edited the term since.
    Adopting the card must not put back what they changed: refused, said in Korean."""
    from core.knowledge.edit import TermUpdate

    registry, intake, second = published()
    registered, _ = intake.register_analysis(second, "run", "s")
    [term_id] = [c for c in registered if registry.candidate("p", c).kind == "term"]
    candidate = registry.candidate("p", term_id)
    edited = recorded(second, [TermUpdate(term="운영 지점", synonyms=["영업 지점"])])
    case = ReviewCase.model_validate(registry.records.get("p", "CASE#" + candidate.case_id).data)
    chosen = ReviewedCandidate(
        id=candidate.id,
        semantic_revision=candidate.semantic_revision,
        support_revision=candidate.support_revision,
    )
    decisions = ExpansionDecisions(registry, intake.identifiers)
    with pytest.raises(ValueError, match="대상 항목이 바뀌었습니다"):
        decisions.prepare(
            "p", candidate.case_id, case.revision, [chosen], "adopt", "값이 사라짐", "alice",
            "adopt-late", edited, 0,
        )  # fmt: skip
