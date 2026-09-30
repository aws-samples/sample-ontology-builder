"""A question asking independent computations is answered as its parts: the question
split (status split, its parts' ids), each part a question of its own in the same
conversation, asked at its question's time by its person, read within that person's
scope exactly as if asked alone (erased with the project like any question:
test_project_deletion.py)."""

from knoria_api.access import Role

CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}
SALES = "game_dw.sales_txn.sales_txn_rows"
COMPOUND = "7월 결제 건수와 가입 유저 수"


class Routed:
    """The model: a spec for each question it is asked, by its words."""

    def __init__(self):
        self.calls = []

    def converse(self, **request):
        # The question is the conversation's last asking; a retry follows it.
        asked = [m for m in request["messages"] if '"question"' in m["content"][0]["text"]]
        text = asked[-1]["content"][0]["text"]
        self.calls.append(text)
        if COMPOUND in text:
            spec = {"answerable": False, "reason": "두 계산", "parts": ["결제 건수", "유저 수"]}
        elif "유저 수" in text:
            users = {"table": "game_dw.user_mst", "column": "guid", "aggregation": "count_distinct"}
            spec = {"answerable": True, "measures": [{**users, "label": "유저 수"}]}
        else:
            spec = {"answerable": True, "measures": [{"metric": SALES, "label": "결제 건수"}]}
        return {
            "output": {"message": {"content": [{"toolUse": {"input": spec}}]}},
            "usage": {"inputTokens": 1, "outputTokens": 1},
        }


def project(client, as_user):
    alice = as_user("alice")
    found = client.post("/projects", json={"name": "p"}, headers=alice).json()["id"]
    client.post(f"/projects/{found}/sources", json={"name": "DW", "config": CONFIG}, headers=alice)
    return found


def ask(client, project_id, text, who, conversation=None):
    body = {"question": text, **({"conversation_id": conversation} if conversation else {})}
    return client.post(f"/projects/{project_id}/questions", json=body, headers=who).json()


def test_a_compound_question_is_split_and_each_part_answered_in_its_conversation(
    app, client, as_user
):
    app.state.question_runner.model_client = Routed
    project_id = project(client, as_user)
    alice = as_user("alice")
    parent = ask(client, project_id, COMPOUND, alice)
    got = client.get(f"/projects/{project_id}/questions/{parent['id']}", headers=alice).json()
    assert got["status"] == "split" and len(got["parts"]) == 2
    listed = client.get(
        f"/projects/{project_id}/conversations/{parent['conversation_id']}/questions",
        headers=alice,
    ).json()["questions"]
    parts = [q for q in listed if q["parent_id"] == parent["id"]]
    assert [q["id"] for q in parts] == got["parts"]
    assert [q["question"] for q in parts] == ["결제 건수", "유저 수"]
    assert {q["status"] for q in parts} == {"answered"}
    # Asked at the question's time, by its person.
    assert {(q["asked_at"], q["asked_by"]) for q in parts} == {(got["asked_at"], "alice")}


def test_each_part_is_read_within_the_askers_scope_as_if_asked_alone(app, client, as_user):
    app.state.question_runner.model_client = Routed
    project_id = project(client, as_user)
    alice, vera = as_user("alice"), as_user("vera")
    app.state.projects.add_member(project_id, "vera", Role.VIEWER)
    shown = SALES.rsplit(".", 1)[0]
    client.put(
        f"/projects/{project_id}/members/vera/scope", json={"tables": [shown]}, headers=alice
    )
    parent = ask(client, project_id, COMPOUND, vera)
    listed = client.get(
        f"/projects/{project_id}/conversations/{parent['conversation_id']}/questions",
        headers=vera,
    ).json()["questions"]
    by_part = {q["question"]: q["status"] for q in listed if q["parent_id"] == parent["id"]}
    alone = {
        text: client.get(
            f"/projects/{project_id}/questions/{ask(client, project_id, text, vera)['id']}",
            headers=vera,
        ).json()["status"]
        for text in by_part
    }
    assert by_part == alone
    assert by_part["결제 건수"] == "answered" and by_part["유저 수"] != "answered"
