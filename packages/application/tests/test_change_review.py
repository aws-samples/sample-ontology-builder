from datetime import UTC, datetime

from application.knowledge.change_review import conflicting_writes
from core.knowledge.edit import TermAdd, TermRemove, TermUpdate
from core.knowledge.model import KnowledgeSnapshot, TermKnowledge


def snapshot():
    return KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        tables=[],
        joins=[],
        metrics=[],
        concepts=[],
        code_domains=[],
        analysis_runs=[],
    )


def test_complementary_fields_do_not_conflict_but_different_definitions_do():
    assert not conflicting_writes(
        snapshot(),
        [
            TermUpdate(term="AU", meaning="7일 로그인"),
            TermUpdate(term="AU", synonyms=["활성 사용자"]),
        ],
    )
    [conflict] = conflicting_writes(
        snapshot(),
        [
            TermUpdate(term="AU", meaning="7일 로그인"),
            TermUpdate(term="AU", meaning="30일 로그인"),
        ],
    )
    assert conflict.target == "term:au" and conflict.fields == ["meaning"]


def test_duplicate_definitions_with_different_provenance_are_not_conflicts():
    def term(source):
        return TermAdd(
            term=TermKnowledge(
                term="AU",
                meaning="7일 로그인",
                synonyms=["사용자", "유저"],
                source=source,
                added_by=source,
                added_at=datetime.now(UTC),
            )
        )

    assert not conflicting_writes(snapshot(), [term("document:1"), term("chat:2")])
    assert not conflicting_writes(
        snapshot(),
        [
            TermUpdate(term="AU", synonyms=["유저", "사용자"]),
            TermUpdate(term="AU", synonyms=["사용자", "유저"]),
        ],
    )


def test_removing_and_editing_the_same_knowledge_needs_a_decision():
    assert conflicting_writes(
        snapshot(),
        [
            TermRemove(term="AU"),
            TermUpdate(term="AU", meaning="7일 로그인"),
        ],
    )[0].fields == ["$remove"]


def test_sequential_add_then_update_is_allowed_within_one_proposed_set():
    term = TermAdd(
        term=TermKnowledge(
            term="AU",
            meaning="Old definition",
            source="doc",
            added_by="editor",
            added_at=datetime.now(UTC),
        )
    )
    edit = TermUpdate(term="AU", meaning="Corrected definition")
    assert conflicting_writes(snapshot(), [], groups=[[term, edit]]) == []
    assert conflicting_writes(snapshot(), [], groups=[[term], [edit]])
