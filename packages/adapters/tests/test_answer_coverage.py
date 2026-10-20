from types import SimpleNamespace

import pytest

from adapters.models.answer_coverage import needed, review_coverage


def turn(question="How do I register a reseller?"):
    return SimpleNamespace(
        question=question,
        text="The reseller uploads device identifiers.",
        messages=[],
        calls=[],
        graph_references={},
        knowledge_version=1,
        source_revisions={"policy": {"analysis_version": 1}},
        question_ids=[],
    )


class Client:
    def __init__(self, status="missing", refs=None):
        self.calls = []
        self.status = status
        self.refs = ["policy"] if refs is None else refs

    def converse(self, **request):
        self.calls.append(request)
        return {
            "usage": {"inputTokens": 10, "outputTokens": 10},
            "output": {
                "message": {
                    "content": [
                        {
                            "toolUse": {
                                "input": {
                                    "requirements": [
                                        {
                                            "requested": "Register the reseller",
                                            "kind": "procedure",
                                            "status": self.status,
                                            "references": self.refs,
                                            "reason": "Uploading a device is a different action.",
                                        }
                                    ]
                                }
                            }
                        }
                    ]
                }
            },
        }


def test_only_procedures_mixed_requests_and_incomplete_calculations_need_the_check():
    assert needed(turn())
    assert not needed(turn("How many devices?"))
    mixed = turn("단말 수와 Failed 의미를 설명해 주세요")
    mixed.calls = [SimpleNamespace(id="c", question_id="q", status="completed", name="ask")]
    assert needed(mixed)


@pytest.mark.parametrize(
    "question",
    [
        "단말 등록 전에 준비해야 할 사전 조건을 문서에서 찾아줘",
        "등록의 필수 요건을 알려줘",
        "사전조건과 준비 사항은?",
        "What prerequisites are needed before registering a device?",
        "Find the requirements for device registration",
        "登録の前提条件と準備は?",
    ],
)
def test_prerequisites_and_preparation_are_checked(question):
    assert needed(turn(question))


def test_a_failed_second_request_is_still_unfinished_without_a_created_question_id():
    asked = turn("Give me the active and inactive device counts")
    asked.calls = [
        SimpleNamespace(id="a", question_id="q", status="completed", name="ask"),
        SimpleNamespace(id="b", question_id=None, status="failed", name="ask"),
    ]
    assert needed(asked)


def test_related_procedures_are_not_complete_and_uncited_claims_remain_unverified():
    client = Client()
    result = review_coverage(client, "model", turn(), metered=False)
    assert result["state"] == "partial"
    assert "ORIGINAL question" in str(client.calls[0]["system"])
    assert "gold" not in client.calls[0]["messages"][0]["content"][0]["text"]
    assert (
        review_coverage(Client("complete", []), "model", turn(), metered=False)["state"]
        == "unverified"
    )
    with pytest.raises(ValueError, match="unknown reference"):
        review_coverage(Client("complete", ["not-read"]), "model", turn(), metered=False)
