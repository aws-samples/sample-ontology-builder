from dataclasses import replace

import pytest

from application.projects.access import Role
from application.questions.agent_models import TurnInput
from application.questions.answer_scope import within_scope
from core.query.firewall import EVERYTHING, DataScope
from packages.apps.answerer.tests.test_agent import Model, run, tool
from packages.apps.api.tests.test_project_graph import seed


def test_sections_have_server_bases_and_scoped_source_answers_keep_a_legacy_guard(
    app,
    client,
    as_user,
    connected,
):
    app.state.agent_chat = True
    actor = "scoped-source-reader"
    app.state.projects.add_member(connected, actor, Role.VIEWER)
    scope = DataScope(tables=frozenset())
    app.state.projects.set_scope(connected, actor, scope)
    seed(app, connected)
    app.state.document_access.set_grant(
        connected,
        "alice",
        "document:guide",
        [actor],
        "Independent source",
        None,
    )
    app.state.project_graph.refresh(connected)
    turn = app.state.agent_service.create(
        connected,
        actor,
        TurnInput(request_id="grounded-source-0001", question="Explain the guide."),
    )
    routing = Model(
        tool("explore_project_knowledge", {}),
        tool(
            "compose_answer",
            {
                "sections": [
                    {
                        "text": "Customers have accounts.",
                        "references": ["guide"],
                    }
                ]
            },
            "answer",
        ),
    )
    events = run(app, routing, connected, turn.id, user=actor)
    assert events[-1]["type"] == "done"
    stored = app.state.agent_service.turns.get(connected, turn.id)
    assert stored.status == "completed", str(stored.messages)
    assert stored.answer_sections[0]["kinds"] == ["source"]
    assert stored.source_scope.as_scope() == replace(scope, documents=frozenset({"document:guide"}))
    assert stored.scope.as_scope() == EVERYTHING
    ordinary = app.state.questions.get(connected, turn.id)
    assert within_scope(ordinary, scope, app.state.question_runner.relations(connected)).withheld
    path = f"/projects/{connected}/chat/questions/{turn.id}"
    current = client.get(path, headers=as_user(actor)).json()
    assert current["answer"]["message"].startswith("**자료 기준 · 미승인**")
    app.state.document_access.set_grant(
        connected,
        "alice",
        "document:guide",
        [],
        "Grant revoked",
        1,
    )
    denied = client.get(path, headers=as_user(actor)).json()
    assert denied["withheld"]
    assert not denied.get("answer")


def test_unknown_references_cannot_choose_an_answer_basis():
    from types import SimpleNamespace

    from application.questions.answer_grounding import resolve

    turn = SimpleNamespace(graph_references={}, source_revisions={}, calls=[])
    with pytest.raises(ValueError, match="Read the evidence"):
        resolve(turn, {"sections": [{"text": "Approved.", "references": ["unread-source"]}]})


def test_one_section_cannot_apply_a_project_label_to_source_prose():
    from types import SimpleNamespace

    from application.questions.answer_grounding import resolve

    turn = SimpleNamespace(
        graph_references={"definition": {"kind": "project", "knowledge_version": 1}},
        source_revisions={"guide": {"analysis_version": 1}},
        calls=[],
    )
    with pytest.raises(ValueError, match="Separate"):
        resolve(
            turn,
            {"sections": [{"text": "The document says...", "references": ["guide", "definition"]}]},
        )


def test_mixed_answer_sections_keep_their_own_scope_publication_and_calculation_basis():
    from types import SimpleNamespace

    from application.questions.answer_grounding import rendered, resolve

    turn = SimpleNamespace(
        knowledge_version=6,
        graph_references={
            "source-node": {
                "kind": "source",
                "documents": ["guide"],
                "manifest": "pinned",
                "scope": {"version": "2025"},
            },
            "concept": {"kind": "project", "knowledge_version": 6},
        },
        source_revisions={"guide": {"analysis_version": 1, "content_version": 1}},
        calls=[SimpleNamespace(question_id="answer-1", status="completed")],
    )
    sections = resolve(
        turn,
        {
            "sections": [
                {"text": "The guide defines a customer.", "references": ["source-node"]},
                {"text": "The current project counts active accounts.", "references": ["concept"]},
                {"text": "There are 42.", "references": ["answer-1"]},
            ]
        },
    )
    assert [s.kinds for s in sections] == [["source"], ["project"], ["calculation"]]
    assert sections[0].references[0]["scope"] == {"version": "2025"}
    assert sections[0].references[0]["sources"][0]["analysis_version"] == 1
    assert sections[2].references[0]["knowledge_version"] == 6
    text = rendered(sections)
    assert (
        "**자료 기준 · 미승인**" in text and "**프로젝트 기준**" in text and "**계산 결과**" in text
    )


@pytest.mark.parametrize(
    ("language", "source_label", "project_label", "calculation_label"),
    [
        ("ko", "자료 기준 · 미승인", "프로젝트 기준", "계산 결과"),
        ("en", "Source-based · not approved", "Project definition", "Calculated result"),
        ("ja", "資料に基づく · 未承認", "プロジェクト基準", "計算結果"),
        (None, "자료 기준 · 미승인", "프로젝트 기준", "계산 결과"),
        ("unsupported", "Source-based · not approved", "Project definition", "Calculated result"),
    ],
)
def test_canonical_prose_labels_source_approval_without_changing_streamed_sections(
    language, source_label, project_label, calculation_label
):
    from application.questions.answer_grounding import AnswerSection, rendered

    sections = [
        AnswerSection(text="The source condition.", kinds=["source"], references=[{"id": "doc"}]),
        AnswerSection(
            text="The project definition.", kinds=["project"], references=[{"id": "term"}]
        ),
        AnswerSection(text="The computed result.", kinds=["calculation"], references=[{"id": "q"}]),
    ]
    before = [section.model_dump() for section in sections]
    assert rendered(sections, language) == (
        f"**{source_label}**\nThe source condition.\n\n"
        f"**{project_label}**\nThe project definition.\n\n"
        f"**{calculation_label}**\nThe computed result."
    )
    # The section UI owns its badges; its paragraph text never receives this prefix.
    assert [section.model_dump() for section in sections] == before
