"""A document defining a word otherwise than a metric: one card in the decision box with
both definitions and the citations, the pending definition a question and the agent's
knowledge tool read, for a whole-data member only. Synthetic documents and tables."""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[3] / "application" / "tests"))
from test_document_definitions import (
    ACTIVE,
    BANDS_DOC,
    BANDS_READ,
    CONTRACT,
    POLICY,
    POLICY_DOC,
    POLICY_READ,
    knowledge_snapshot,
)

from application.knowledge.expansion_intake import ExpansionIntake
from application.knowledge.knowledge_store import publish_version
from application.projects.access import Role
from core.query.firewall import DataScope
from knoria_api.auth import Principal
from knoria_api.mcp_bridge import project_client


def seeded(app, client, as_user) -> str:
    project = client.post("/projects", json={"name": "Vendors"}, headers=as_user("alice")).json()[
        "id"
    ]
    app.state.projects.add_member(project, "bob", Role.VIEWER)
    app.state.projects.set_scope(project, "bob", DataScope(tables=frozenset({"shop.purchase"})))
    known = knowledge_snapshot().model_copy(update={"project_id": project})
    publish_version(
        app.state.artifacts, app.state.knowledge, known, origin="test", applied="automatic",
        replaces=None,
    )  # fmt: skip
    # As the deployed observe mode registers each document after it publishes.
    intake = ExpansionIntake(
        app.state.expansion_registry,
        "observe",
        app.state.identifiers,
        app.state.knowledge,
    )
    for document, analysis in ((POLICY_DOC, POLICY_READ), (BANDS_DOC, BANDS_READ)):
        document = document.model_copy(update={"project_id": project})
        app.state.documents.put(document)
        intake.document(document, analysis.model_copy(update={"project_id": project}))
    return project


def test_the_card_shows_both_definitions_cited_and_questions_read_them(app, client, as_user):
    project = seeded(app, client, as_user)
    root = f"/projects/{project}/knowledge/decisions"
    listed = client.get(root + "?limit=20", headers=as_user("alice")).json()
    [card] = [item for item in listed["items"] if "definitions" in item]
    assert listed["total"] == 1  # the agreeing and unmatched definitions ask nothing
    assert (
        card["kind"] == "registry" and card["title"] == "'Active vendor'을(를) 어떤 정의로 볼까요?"
    )
    shown = card["definitions"]
    assert {d["meaning"] for d in shown["documents"]} == {POLICY, CONTRACT}
    assert all(d["citations"] for d in shown["documents"])
    assert shown["data"] == [
        {"metric": ACTIVE.id, "label": "Active vendors", "conditions": "active_flag = Y"}
    ]
    assert POLICY in card["reason"] and "active_flag = Y" in card["reason"]
    # The registry's review lists it as a decision; the other definitions are source only.
    cases = client.get(f"/projects/{project}/knowledge/review/cases", headers=as_user("alice"))
    assert [c["target"] for c in cases.json()["items"]] == ["active vendor"]

    pending = client.get(root + "/definitions", headers=as_user("alice")).json()
    assert {d["meaning"] for d in pending["items"]} == {POLICY, CONTRACT}
    assert client.get(root + "/definitions", headers=as_user("bob")).status_code == 403
    # A question of a whole-data member reads them; one kept to part of the data does not.
    runner = app.state.question_runner
    assert len(runner.snapshot(project, "alice")._document_definitions) == 2
    assert runner.snapshot(project, "bob")._document_definitions == []


def test_the_agent_knowledge_tool_sees_the_pending_definition(app, client, as_user):
    project = seeded(app, client, as_user)

    async def listed(user: str, query: str):
        async with project_client(app, Principal(user, user), project) as tools:
            return await tools.call("list_metrics", query=query)

    found = asyncio.run(listed("alice", "active"))
    assert {d["meaning"] for d in found["pending_definitions"]} == {POLICY, CONTRACT}
    assert found["pending_definitions"][0]["metrics"] == [ACTIVE.id]
    assert "Do not choose one" in found["pending_definitions_rule"]
    # Another word: none; a member kept to part of the data: none, the metrics as before.
    assert "pending_definitions" not in asyncio.run(listed("alice", "subtotal"))
    assert "pending_definitions" not in asyncio.run(listed("bob", "active"))


def test_a_question_asks_which_definition_and_the_choice_is_learned(app, client, as_user, model):
    project = seeded(app, client, as_user)
    model.spec = {"answerable": True, "measures": [{"metric": ACTIVE.id, "label": "거래처"}]}
    asked = client.post(
        f"/projects/{project}/questions",
        json={"question": "How many active vendors do we have?"},
        headers=as_user("alice"),
    ).json()
    assert asked["status"] == "needs_clarification", asked
    clarification = asked["answer"]["clarification"]
    assert clarification["kind"] == "choice" and clarification["term"] == "Active vendor"
    labels = [o["label"] for o in clarification["options"]]
    assert labels[:2] == ["문서의 정의 (Purchasing policy.pdf)", "문서의 정의 (Approval bands.pdf)"]
    assert labels[2].startswith("Active vendors")
    assert asked["answer"]["sql"] == ""
    # The person picks the policy's definition and keeps it: learned as a term.
    model.spec = {"answerable": False, "reason": "발주 승인 기록이 없습니다."}
    again = client.post(
        f"/projects/{project}/questions/{asked['id']}/reply",
        json={"option": 0, "remember": True},
        headers=as_user("alice"),
    ).json()
    added = again["knowledge_added"]
    assert added["term"] == "Active vendor" and POLICY in added["meaning"]
    assert again["status"] != "needs_clarification"
    # Their next question reads the word as taught: not asked again.
    model.spec = {"answerable": True, "measures": [{"metric": ACTIVE.id, "label": "거래처"}]}
    later = client.post(
        f"/projects/{project}/questions",
        json={"question": "active vendors this month"},
        headers=as_user("alice"),
    ).json()
    assert later["status"] != "needs_clarification"
    assert POLICY in str(model.calls[-1])
