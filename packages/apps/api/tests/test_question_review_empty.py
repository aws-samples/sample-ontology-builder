"""An unresolved empty result keeps its refusal through intake, storage and MCP reads."""

import asyncio

from mcp_contract.data import read
from mcp_contract.views import answer_view

from core.query.refusals import UNRESOLVED_EMPTY

CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}


def test_an_empty_review_refusal_is_stored_and_read_without_a_second_execution(
    app, client, as_user, model, source_queries, scoped, monkeypatch
):
    headers = as_user("alice")
    project = client.post("/projects", json={"name": "p"}, headers=headers).json()["id"]
    source = client.post(
        f"/projects/{project}/sources", json={"name": "DW", "config": CONFIG}, headers=headers
    )
    assert source.status_code < 300
    model.spec = scoped(
        project,
        {
            "answerable": True,
            "records_from": {"table": "game_dw.sales_txn"},
            "dimensions": [{"table": "game_dw.sales_txn", "column": "guid", "label": "User"}],
        },
    )
    runner = app.state.question_runner
    runner.review = True
    monkeypatch.setattr(runner, "later", lambda *args, **kwargs: [])
    write = model.converse
    reviews = []

    def converse(**request):
        if request["toolConfig"]["tools"][0]["toolSpec"]["name"] != "record_review":
            return write(**request)
        reviews.append(request)
        return {
            "output": {
                "message": {
                    "content": [
                        {
                            "toolUse": {
                                "input": {
                                    "answers": False,
                                    "kind": "other",
                                    "problem": "The selected population may omit requested users.",
                                    "stated": "users and their purchases",
                                }
                            }
                        }
                    ]
                }
            }
        }

    monkeypatch.setattr(model, "converse", converse)
    source_queries.sql.clear()
    response = client.post(
        f"/projects/{project}/questions",
        json={"question": "Show users and their purchases."},
        headers=headers,
    )
    assert response.status_code == 202
    question_id = response.json()["id"]
    stored = app.state.questions.get(project, question_id)
    assert stored.status == "not_answerable"
    assert stored.answer.status == "not_answerable"
    assert stored.answer.refusal.code == UNRESOLVED_EMPTY
    assert len(reviews) == 2  # The existing single rewrite, no new review was introduced.
    assert source_queries.sql and stored.answer.sql in source_queries.sql
    executed, reviewed = len(source_queries.sql), len(reviews)
    public = client.get(f"/projects/{project}/questions/{question_id}", headers=headers).json()
    assert public["status"] == "not_answerable"
    assert public["answer"]["refusal"]["code"] == UNRESOLVED_EMPTY
    assert public["answer"]["sql"] == stored.answer.sql
    assert public["answer"]["message"] == stored.answer.message
    assert public["error"] == stored.answer.message
    small = answer_view(project, public)
    assert small["status"] == "not_answerable" and small["total_rows"] is None
    assert small["refusal"]["code"] == UNRESOLVED_EMPTY

    class Api:
        async def get(self, path, params=None):
            result = client.get(path, params=params, headers=headers)
            assert result.status_code == 200
            return result.json()

    full = asyncio.run(read(Api(), project, "question", question_id))
    assert full["encoding"] == "json"
    assert full["data"]["status"] == "not_answerable"
    assert full["data"]["answer"]["refusal"]["code"] == UNRESOLVED_EMPTY
    assert full["data"]["answer"].get("total_rows") is None
    assert full["data"]["answer"]["fallthrough"][0]["kind"] == "doubted"
    assert len(source_queries.sql) == executed and len(reviews) == reviewed
