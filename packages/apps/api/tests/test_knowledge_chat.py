from datetime import UTC, datetime

import pytest

from application.knowledge.chat_store import ChatAbout, ChatMessage, ChatProposal, KnowledgeChat

CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}


@pytest.fixture
def project_id(client, as_user):
    return client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]


def connected(client, project_id, as_user):
    client.post(
        f"/projects/{project_id}/sources",
        json={"name": "DW", "config": CONFIG},
        headers=as_user("alice"),
    )


TERM = {
    "kind": "term.add",
    "term": {
        "term": "결제 건",
        "meaning": "매출 거래 한 건",
        "refers": [{"table": "game_dw.sales_txn"}],
        "source": "chat:chat-1",
        "added_by": "alice",
        "added_at": "2026-09-24T10:00:00+00:00",
    },
}


def other_term(word):
    return {**TERM, "term": {**TERM["term"], "term": word}}


def waiting(client, project_id, as_user, change, who="alice"):
    return client.post(
        f"/projects/{project_id}/knowledge/changes",
        json={"title": "문서에서 제안", "changes": [change]},
        headers=as_user(who),
    ).json()


def chat_with(client, project_id, proposal, who="alice"):
    """A conversation as the steward records it, its reply carrying `proposal`."""
    now = datetime.now(UTC)
    chat = KnowledgeChat(
        id="chat-1",
        project_id=project_id,
        started_by=who,
        started_at=now,
        updated_at=now,
        title="문서 검토",
        about=ChatAbout(kind="document", id="d1", title="memo.md"),
        messages=[
            ChatMessage(role="user", text="묶어서 반영해 주세요", at=now),
            ChatMessage(
                role="assistant",
                text="대기 중인 것과 묶었습니다.",
                at=now,
                proposal=ChatProposal.model_validate(proposal),
            ),
        ],
        knowledge_version=1,
    )
    client.app.state.knowledge_chats.put(chat)
    return chat


def changes_of(client, project_id, as_user):
    found = client.get(f"/projects/{project_id}/knowledge/changes", headers=as_user("alice"))
    return {c["id"]: c for c in found.json()["changes"]}


def test_sending_a_proposal_for_review_withdraws_what_it_replaces(client, project_id, as_user):
    connected(client, project_id, as_user)
    duplicate = waiting(client, project_id, as_user, other_term("결제건"))
    chat_with(
        client, project_id, {"summary": "합침", "changes": [TERM], "replaces": [duplicate["id"]]}
    )

    sent = client.post(
        f"/projects/{project_id}/knowledge/chats/chat-1/messages/1/accept",
        headers=as_user("alice"),
    ).json()
    proposal = sent["messages"][1]["proposal"]
    assert proposal["decided"] == "review"
    changes = changes_of(client, project_id, as_user)
    assert changes[duplicate["id"]]["status"] == "discarded"
    new = changes[proposal["change_id"]]
    assert (new["status"], new["origin"]) == ("pending", "chat:chat-1")
    # Nothing changed the knowledge: it waits for review.
    knowledge = client.get(
        f"/projects/{project_id}/knowledge/pages", headers=as_user("alice")
    ).json()["data"]
    assert knowledge["snapshot"]["terms"] == []


def test_an_editor_applies_a_proposal_with_the_waiting_changes_it_names_as_one_version(
    client, project_id, as_user
):
    connected(client, project_id, as_user)
    before = client.get(f"/projects/{project_id}/knowledge/pages", headers=as_user("alice")).json()[
        "data"
    ]
    from_document = waiting(client, project_id, as_user, other_term("거래"))
    chat_with(
        client, project_id, {"summary": "함께", "changes": [TERM], "applies": [from_document["id"]]}
    )

    applied = client.post(
        f"/projects/{project_id}/knowledge/chats/chat-1/messages/1/apply",
        headers=as_user("alice"),
    ).json()
    proposal = applied["messages"][1]["proposal"]
    version = before["snapshot"]["version"] + 1
    assert (proposal["decided"], proposal["applied_version"]) == ("applied", version)
    changes = changes_of(client, project_id, as_user)
    assert {
        changes[i]["applied_version"] for i in (from_document["id"], proposal["change_id"])
    } == {version}
    knowledge = client.get(
        f"/projects/{project_id}/knowledge/pages", headers=as_user("alice")
    ).json()["data"]
    assert {t["term"] for t in knowledge["snapshot"]["terms"]} == {"결제 건", "거래"}
    # Deciding twice changes nothing.
    again = client.post(
        f"/projects/{project_id}/knowledge/chats/chat-1/messages/1/apply",
        headers=as_user("alice"),
    ).json()
    assert again["messages"][1]["proposal"] == proposal


def test_a_proposal_naming_a_change_that_no_longer_waits_is_refused(client, project_id, as_user):
    connected(client, project_id, as_user)
    chat_with(client, project_id, {"summary": "x", "applies": ["change-gone"]})
    refused = client.post(
        f"/projects/{project_id}/knowledge/chats/chat-1/messages/1/apply",
        headers=as_user("alice"),
    )
    assert refused.status_code == 404


def test_a_conversation_is_its_starters_alone(client, project_id, as_user):
    chat_with(client, project_id, {"summary": "x", "changes": [TERM]})
    mine = client.get(f"/projects/{project_id}/knowledge/chats", headers=as_user("alice"))
    assert [c["id"] for c in mine.json()["chats"]] == ["chat-1"]
    other = client.get(f"/projects/{project_id}/knowledge/chats/chat-1", headers=as_user("bob"))
    assert other.status_code == 404


@pytest.fixture
def client(reviewed_client):
    return reviewed_client


def test_a_proposal_sent_twice_at_once_waits_as_one_change_set(client, project_id, as_user):
    """Both reads saw it undecided (two clicks at once): its change set is named by its
    message, so the second is the first again, not a second set to review."""
    connected(client, project_id, as_user)
    chat = chat_with(client, project_id, {"summary": "용어", "changes": [TERM]})
    accept = f"/projects/{project_id}/knowledge/chats/chat-1/messages/1/accept"
    first = client.post(accept, headers=as_user("alice")).json()
    # As if the second click had read the chat before the first wrote it back.
    client.app.state.knowledge_chats.put(chat)
    second = client.post(accept, headers=as_user("alice")).json()
    assert (
        first["messages"][1]["proposal"]["change_id"]
        == second["messages"][1]["proposal"]["change_id"]
    )
    pending = [
        c for c in changes_of(client, project_id, as_user).values() if c["status"] == "pending"
    ]
    assert len(pending) == 1
