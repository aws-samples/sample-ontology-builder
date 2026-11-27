from datetime import UTC, datetime

import pytest

from core.knowledge.model import (
    ColumnKnowledge,
    KnowledgeSnapshot,
    TableKnowledge,
    TermKnowledge,
    TermRef,
)
from core.query import direct, intent, sparql
from core.query.answer import answer
from core.query.firewall import DataScope, visible
from core.query.grounding import check, requirements
from core.query.linking import Bm25, documents, tier0
from core.source_context.model import (
    Binding,
    BoundContext,
    Citation,
    Claim,
    Collection,
    Dataset,
    Revision,
    Target,
    TermChoice,
    UploadOrigin,
)
from core.source_context.project import apply_context, runtime_view

NOW = datetime(2026, 10, 1, tzinfo=UTC)
REGISTRY = Collection(id="registry", name="profiles", service="Enrollment")
TELEMETRY = Collection(id="telemetry", name="devices", service="Telemetry")
MISSING = Collection(id="missing", name="licenses", service="Billing")


def revision(terms, *, id="a" * 64):
    return Revision(
        id=id,
        project_id="project",
        source_id="source",
        created_at=NOW,
        created_by="editor",
        context=BoundContext(
            source_id="source",
            catalog_key="capture",
            materials=[],
            collections=[REGISTRY, TELEMETRY, MISSING],
            datasets=[
                Dataset(
                    id=collection.id,
                    source_id="source",
                    root_table=table,
                    tables=[table],
                    collection_id=collection.id,
                    origin=UploadOrigin(region="EU"),
                )
                for collection, table in [(REGISTRY, "db.registry"), (TELEMETRY, "db.telemetry")]
            ],
            bindings=[
                Binding(
                    id="assigned",
                    material="doc",
                    collection=REGISTRY,
                    status="exact",
                    accepted=True,
                    claim=Claim(
                        id="claim",
                        collection=REGISTRY.id,
                        path=["k:assignedAt"],
                        description="디바이스에 라이선스를 할당한 시각",
                        citation=Citation(segment=0, quote="할당한 시각", start=0, end=6),
                    ),
                    targets=[
                        Target(
                            dataset=REGISTRY.id,
                            table="db.registry",
                            column="assigned_at",
                            path=["k:assignedAt"],
                            type="timestamp",
                        )
                    ],
                )
            ],
            terms=terms,
        ),
    )


def snapshot():
    return KnowledgeSnapshot(
        project_id="project",
        version=1,
        created_at=NOW,
        analysis_runs=[],
        tables=[
            TableKnowledge(
                id=id,
                source_id="source",
                database="db",
                name=id.split(".")[1],
                columns=[
                    ColumnKnowledge(name="id", type="string", role="identifier"),
                    ColumnKnowledge(name="assigned_at", type="timestamp", role="time"),
                ],
            )
            for id in ["db.registry", "db.telemetry"]
        ],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
    )


def projected(terms):
    rev = revision(terms)
    found = apply_context(snapshot(), rev)
    found._source_context = runtime_view(found, [rev], whole=True)
    return found, rev


def test_known_term_without_source_is_not_answered_from_another_services_reference_ids():
    found, _ = projected(
        [
            TermChoice(
                term="청구 라이선스",
                meaning="청구 서비스의 원장",
                collections=[MISSING.id],
                requirement="resource",
            ),
        ]
    )
    result = answer("청구 라이선스 목록을 보여줘", found)
    assert result.status == "not_answerable"
    assert result.refusal.code == "grounding.source_unavailable"
    assert not result.sql and not result.rows and result.tokens == {}
    assert "뜻은 설명 자료에 있지만" in result.message


def test_all_paths_receive_same_approved_facts_and_available_columns_are_searchable():
    found, _ = projected(
        [
            TermChoice(
                term="등록 프로파일", meaning="등록 서비스의 원장", collections=[REGISTRY.id]
            ),
        ]
    )
    catalogs = [intent.catalog(found), direct.catalog(found), sparql.vocabulary(found)]
    assert (
        catalogs[0]["source_context"]
        == catalogs[1]["source_context"]
        == catalogs[2]["source_context"]
    )
    ranked = Bm25(documents(found)).rank("라이선스를 할당한 시각")
    assert ranked[0][0] == "db.registry"
    assert "Enrollment" in tier0(found)[0][-1] and "EU" in tier0(found)[0][-1]
    for catalog in catalogs[:2]:
        assert "할당한 시각" in str(catalog["tables"])


def test_a_project_without_source_context_is_asked_and_linked_as_before():
    """No context attached: the requests the paths render and the tables linking ranks are
    the release before's, however the knowledge describes its columns and terms."""
    plain = snapshot()
    plain.tables[0].columns[1].description = "라이선스를 할당한 시각"
    plain.tables[0].columns[1].source_description = "assignment time"
    plain.terms = [
        TermKnowledge(
            term="등록 프로파일",
            meaning="등록 서비스의 원장",
            synonyms=["프로파일 원장"],
            refers=[TermRef(table="db.registry")],
            source="editor",
            added_by="editor",
            added_at=NOW,
        )
    ]
    catalogs = [intent.catalog(plain), direct.catalog(plain), sparql.vocabulary(plain)]
    assert all("source_context" not in c and "source_context_rules" not in c for c in catalogs)
    assert direct.catalog(plain)["terms"] == [
        {"term": "등록 프로파일", "meaning": "등록 서비스의 원장"}
    ]
    for catalog in catalogs[:2]:
        assert "할당한 시각" not in str(catalog["tables"])
    assert not {"할당", "assignment"} & set(documents(plain)["db.registry"])
    assert tier0(plain) == [[t.id, t.label, t.role, t.description[:80]] for t in plain.tables]
    assert check(plain, "등록 프로파일 목록", {"db.telemetry"}) is None


def test_registered_resource_scope_is_checked_against_actual_tables():
    found, _ = projected(
        [
            TermChoice(
                term="등록 프로파일",
                meaning="등록 서비스의 원장",
                collections=[REGISTRY.id],
                requirement="resource",
            ),
        ]
    )
    assert check(found, "등록 프로파일을 보여줘", {"db.registry"}) is None
    refusal = check(found, "등록 프로파일을 보여줘", {"db.telemetry"})
    assert refusal.code == "grounding.reference_only"
    assert (
        check(found, "등록 프로파일과 텔레메트리를 비교해줘", {"db.registry", "db.telemetry"})
        is None
    )


def test_matching_uses_registered_names_boundaries_and_the_longest_defined_phrase():
    found, _ = projected(
        [
            TermChoice(term="EC", meaning="등록 원장", collections=[REGISTRY.id]),
            TermChoice(
                term="EC 참조 ID", meaning="텔레메트리의 참조 값", collections=[TELEMETRY.id]
            ),
        ]
    )
    assert not requirements(found, "ECS 프로파일")
    assert [t["term"] for t in requirements(found, "EC는 무엇이야")] == ["EC"]
    assert [t["term"] for t in requirements(found, "EC 참조 ID만 보여줘")] == ["EC 참조 ID"]
    assert check(found, "EC 참조 ID만 보여줘", {"db.telemetry"}) is None


def test_translated_aliases_added_for_a_question_keep_the_same_source_requirement():
    found, _ = projected(
        [TermChoice(term="청구 원장", meaning="청구 원본 데이터", collections=[MISSING.id])]
    )
    found.terms[0].synonyms.append("billing registry")
    assert check(found, "show billing registry").code == "grounding.source_unavailable"


def test_current_state_or_missing_recent_events_does_not_prove_lifetime_absence():
    found, _ = projected(
        [
            TermChoice(
                term="한 번도 등록하지 않은 단말",
                meaning="생애 등록 이벤트가 없는 단말",
                requirement="lifetime",
                collections=[REGISTRY.id],
            ),
        ]
    )
    result = answer("한 번도 등록하지 않은 단말을 찾아줘", found)
    assert result.refusal.code == "grounding.history_unverified"
    assert "보존 기간" in result.message
    assert result.status == "not_answerable"


def test_an_unsettled_business_definition_is_asked_without_running_a_query():
    found, _ = projected(
        [
            TermChoice(
                term="사용 중인 프로파일",
                meaning="할당 기준인지 실제 등록 기준인지 미확정",
                requirement="definition_required",
                collections=[REGISTRY.id],
            ),
        ]
    )
    result = answer("사용 중인 프로파일 목록", found)
    assert result.status == "needs_clarification"
    assert result.clarification.term == "사용 중인 프로파일"
    assert result.refusal.code == "grounding.definition_required"


def test_explaining_a_term_alone_does_not_create_missing_source_rows():
    found, _ = projected(
        [
            TermChoice(
                term="청구 라이선스", meaning="청구 서비스의 원장", collections=[MISSING.id]
            ),
        ]
    )
    found.terms[0] = found.terms[0].model_copy(
        update={"source": "conversation:one", "meaning": "라이선스 청구를 맡는 서비스"}
    )
    assert check(found, "청구 라이선스를 보여줘").code == "grounding.source_unavailable"
    # An explicit choice of narrower, grounded references can ask another question.
    found.terms[0] = found.terms[0].model_copy(
        update={"refers": [TermRef(table="db.telemetry", column="id")]}
    )
    assert check(found, "청구 라이선스를 보여줘", {"db.telemetry"}) is None


def test_scoped_context_and_snapshot_do_not_reveal_unavailable_inventory_or_hidden_evidence():
    found, rev = projected(
        [
            TermChoice(term="청구 라이선스", meaning="숨겨진 제공 범위", collections=[MISSING.id]),
            TermChoice(
                term="생애 최초",
                meaning="assigned_at의 전체 이력이 보장됨",
                collections=[REGISTRY.id],
                requirement="lifetime",
                proof="first_event",
                evidence_bindings=["assigned"],
            ),
        ]
    )
    scope = DataScope(
        tables=frozenset({"db.registry"}), denied_columns=frozenset({"db.registry.assigned_at"})
    )
    seen = visible(found, scope)
    assert not seen.terms
    view = runtime_view(seen, [rev], whole=False)
    assert not view["terms"]
    assert all(c["id"] != MISSING.id for c in view["collections"])
    assert "assigned_at" not in str(view)


def test_new_context_does_not_overwrite_a_persons_definition_or_keep_removed_context_terms():
    found, _ = projected(
        [
            TermChoice(term="삭제할 용어", meaning="이전 설명"),
            TermChoice(term="사람의 용어", meaning="이전 설명"),
        ]
    )
    found.terms[1] = TermKnowledge(
        term="사람의 용어",
        meaning="사람이 정정한 정의",
        source="editor",
        added_by="editor",
        added_at=NOW,
    )
    changed = apply_context(
        found,
        revision(
            [
                TermChoice(term="사람의 용어", meaning="새 문서의 정의"),
            ],
            id="b" * 64,
        ),
    )
    assert [(t.term, t.meaning) for t in changed.terms] == [("사람의 용어", "사람이 정정한 정의")]


def test_a_recorded_term_correction_outlives_removing_its_original_document_term():
    found, _ = projected([TermChoice(term="정정한 용어", meaning="문서의 정의")])
    found.terms[0].meaning = "사람이 바꾼 정의"
    found.edits = [{"kind": "term.update", "term": "정정한 용어", "meaning": "사람이 바꾼 정의"}]
    changed = apply_context(found, revision([], id="b" * 64))
    assert [(t.term, t.meaning) for t in changed.terms] == [("정정한 용어", "사람이 바꾼 정의")]


@pytest.mark.parametrize("path", [direct.answer_directly])
def test_fallback_without_source_does_not_call_a_model(path):
    found, _ = projected(
        [TermChoice(term="missing records", meaning="missing", collections=[MISSING.id])]
    )
    result = path(
        "list missing records",
        found,
        client=None,
        model_id="unused",
        run_sql=lambda *_: pytest.fail("query must not run"),
        today=NOW.date(),
    )
    assert result.status == "not_answerable" and not result.sql


def test_a_plain_definition_is_no_list_a_question_must_read_from_its_own_records():
    """The registry's word defined plainly (a tenant's id, held by the telemetry too): a
    question naming it is answered from the telemetry, not refused as reading another
    service's reference ids, which a list or target term (resource) still is."""
    found, _ = projected(
        [TermChoice(term="등록 ID", meaning="등록 원장의 키", collections=[REGISTRY.id])]
    )
    assert check(found, "등록 ID 기준 텔레메트리 건수", {"db.telemetry"}) is None
    listed, _ = projected(
        [
            TermChoice(
                term="등록 ID",
                meaning="등록 원장의 키",
                collections=[REGISTRY.id],
                requirement="resource",
            )
        ]
    )
    refusal = check(listed, "등록 ID 기준 텔레메트리 건수", {"db.telemetry"})
    assert refusal is not None and refusal.code == "grounding.reference_only"
