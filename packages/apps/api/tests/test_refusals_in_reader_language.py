"""A refusal the code says itself (the model too busy, the knowledge past its budget) reaches
an API or MCP reader in the asker's language, after the "[code] " the web says it by; a
question in Korean keeps the words the web's catalog is keyed by (locales/ko/server.ts)."""

import asyncio
import re

import pytest
from botocore.exceptions import ClientError

from knoria_api.auth import Principal
from knoria_api.mcp_bridge import project_client

CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}
HANGUL = re.compile(r"[가-힣]")


@pytest.fixture
def project(client, as_user, model):
    made = client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]
    client.post(
        f"/projects/{made}/sources", json={"name": "DW", "config": CONFIG}, headers=as_user("alice")
    )

    def busy(**request):
        raise ClientError(
            {"Error": {"Code": "ThrottlingException", "Message": "Too many requests"}}, "Converse"
        )

    model.converse = model.answering = busy
    return made


def said(question: dict) -> str:
    return (question.get("answer") or {}).get("message") or question.get("error") or ""


def test_a_busy_model_is_said_in_english_to_an_english_question_over_the_api(
    client, as_user, project
):
    asked = client.post(
        f"/projects/{project}/questions",
        json={"question": "How many payments were there?"},
        headers=as_user("alice"),
    ).json()
    message = said(asked)
    assert message.startswith("[model.busy] "), asked
    assert "too busy to answer right now" in message
    assert not HANGUL.search(message)


def test_a_busy_model_is_said_in_english_to_an_english_question_over_mcp(app, project):
    async def asked():
        async with project_client(app, Principal("alice", "alice"), project) as tools:
            return await tools.call("ask", question="How many payments were there?")

    found = asyncio.run(asked())
    assert found["message"].startswith("[model.busy] "), found
    assert "too busy to answer right now" in found["message"]
    assert not HANGUL.search(found["message"])


def test_a_korean_question_keeps_the_words_the_web_translates_by_its_code(client, as_user, project):
    asked = client.post(
        f"/projects/{project}/questions", json={"question": "결제 건수"}, headers=as_user("alice")
    ).json()
    message = said(asked)
    assert message.startswith("[model.busy] "), asked
    assert message.endswith(
        ": 모델이 지금 요청이 많아 답하지 못했습니다. 잠시 뒤 다시 물어 주세요."
    )
