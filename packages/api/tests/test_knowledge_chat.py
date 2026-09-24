import pytest

CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}
ROWS_METRIC = "game_dw.sales_txn.sales_txn_rows"


@pytest.fixture
def project_id(client, as_user):
    return client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]


def connected(client, project_id, as_user):
    client.post(
        f"/projects/{project_id}/sources",
        json={"name": "DW", "config": CONFIG},
        headers=as_user("alice"),
    )


def ask(client, project_id, headers, text="결제 건수"):
    return client.post(
        f"/projects/{project_id}/questions", json={"question": text}, headers=headers
    )


TERM = {
    "kind": "term.add",
    "term": {
        "term": "결제 건",
        "meaning": "매출 거래 한 건",
        "refers": [{"table": "game_dw.sales_txn"}],
        "source": "",
        "added_by": "",
        "added_at": "",
    },
}


class Steward:
    """Bedrock converse for the steward: the given replies, one per call."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.sent: list[list] = []

    def converse(self, **request):
        self.sent.append(list(request["messages"]))
        content, stop = self.replies.pop(0)
        return {
            "output": {"message": {"role": "assistant", "content": content}},
            "stopReason": stop,
            "usage": {},
        }


def use(name, input, id):
    return {"toolUse": {"toolUseId": id, "name": name, "input": input}}


@pytest.fixture
def answered(client, project_id, as_user, model):
    connected(client, project_id, as_user)
    model.spec = {"answerable": True, "measures": [{"metric": ROWS_METRIC, "label": "결제 건수"}]}
    return ask(client, project_id, as_user("alice")).json()


def test_a_conversation_about_an_answer_measures_proposes_and_waits_for_review(
    client, project_id, as_user, answered, source_queries
):
    steward = Steward(
        (
            [use("measure", {"measures": [{"metric": ROWS_METRIC, "label": "건수"}]}, "t1")],
            "tool_use",
        ),
        ([use("propose", {"summary": "용어 결제 건", "changes": [TERM]}, "t2")], "tool_use"),
        ([{"text": "세어 보니 0건입니다. '결제 건' 용어를 제안했습니다."}], "end_turn"),
    )
    client.app.state.question_runner.model_client = lambda: steward
    asked = len(source_queries.sql)
    started = client.post(
        f"/projects/{project_id}/knowledge/chats",
        json={"message": "결제 건은 거래 한 건이에요", "question_id": answered["id"]},
        headers=as_user("alice"),
    )
    assert started.status_code == 202
    chat = started.json()
    assert chat["status"] == "idle"
    # The steward read the answer the conversation is about.
    first = steward.sent[0][0]["content"][0]["text"]
    assert (
        first.startswith(f"질문: {answered['question']}") and "결제 건은 거래 한 건이에요" in first
    )
    user, reply = chat["messages"]
    assert (user["role"], reply["role"]) == ("user", "assistant")
    assert reply["text"].startswith("세어 보니 0건")
    # It measured through the compiler, on the data.
    assert len(source_queries.sql) == asked + 1
    assert reply["checks"][0]["label"] == "건수"
    assert reply["proposal"]["changes"][0]["term"]["added_by"] == "alice"

    accepted = client.post(
        f"/projects/{project_id}/knowledge/chats/{chat['id']}/messages/1/accept",
        headers=as_user("alice"),
    ).json()
    change = accepted["messages"][1]["proposal"]["change_id"]
    [pending] = client.get(
        f"/projects/{project_id}/knowledge/changes", headers=as_user("alice")
    ).json()["changes"]
    assert (pending["id"], pending["status"], pending["origin"]) == (
        change,
        "pending",
        f"chat:{chat['id']}",
    )
    # Nothing changed the knowledge: it waits for review.
    knowledge = client.get(f"/projects/{project_id}/knowledge", headers=as_user("alice")).json()
    assert knowledge["snapshot"]["terms"] == []

    # The next message continues the same exchange, tools and all.
    steward.replies.append(([{"text": "네, 그렇게 두겠습니다."}], "end_turn"))
    again = client.post(
        f"/projects/{project_id}/knowledge/chats/{chat['id']}/messages",
        json={"message": "좋아요"},
        headers=as_user("alice"),
    ).json()
    assert [m["role"] for m in again["messages"]] == ["user", "assistant", "user", "assistant"]
    assert len(steward.sent[-1]) == 7  # 6 of the first turn and the new message


def test_a_conversation_is_its_starters_alone(client, project_id, as_user, answered):
    client.app.state.question_runner.model_client = lambda: Steward(
        ([{"text": "안녕하세요"}], "end_turn")
    )
    chat = client.post(
        f"/projects/{project_id}/knowledge/chats",
        json={"message": "이탈 유저 정의를 보고 싶어요"},
        headers=as_user("alice"),
    ).json()
    assert chat["about"] is None and chat["title"] == "이탈 유저 정의를 보고 싶어요"
    other = client.get(
        f"/projects/{project_id}/knowledge/chats/{chat['id']}", headers=as_user("bob")
    )
    assert other.status_code == 404
