from types import SimpleNamespace

import pytest

from adapters.models.answer_coverage import needed, review_coverage
from application.questions.agent_words import untrusted


def turn(question="How do I register a reseller?", read=("policy",)):
    """A turn that read the documents `read` (none: a data question answered by its
    calculations alone)."""
    return SimpleNamespace(
        question=question,
        text="The reseller uploads device identifiers.",
        messages=[],
        calls=[],
        graph_references={},
        knowledge_version=1,
        source_revisions={name: {"analysis_version": 1} for name in read},
        question_ids=[],
    )


class Client:
    """Reviews an answer: every request of `items` is asked, and those it completes are said
    nothing more of."""

    def __init__(self, refs=None, items=None):
        self.calls = []
        self.items = items or [
            {
                "asked": "register a reseller",
                "requested": "Register the reseller",
                "kind": "procedure",
                "status": "missing",
                "references": ["policy"] if refs is None else refs,
                "reason": "Uploading a device is a different action.",
            }
        ]

    def converse(self, **request):
        self.calls.append(request)
        found = {
            "asked": [item["asked"] for item in self.items],
            "open": [item for item in self.items if item["status"] != "complete"],
        }
        return {
            "usage": {"inputTokens": 10, "outputTokens": 10},
            "output": {"message": {"content": [{"toolUse": {"input": found}}]}},
        }


def finished(asked: SimpleNamespace, procedure: bool, tool: str = "begin_answer"):
    """The turn finished by its final-answer tool, saying whether a procedure is asked."""
    asked.calls = [
        *asked.calls,
        SimpleNamespace(
            id=tool, question_id=None, status="completed", name=tool,
            arguments={"procedure_asked": procedure},
        ),
    ]  # fmt: skip
    return asked


def test_procedures_mixed_requests_and_incomplete_calculations_need_the_check():
    """Decided by what the turn did and its model said (procedure_asked), never by the
    question's words: the word lists that once found a procedure are gone; a source
    answer saying none streams unchecked."""
    assert needed(finished(turn(), True))
    assert needed(finished(turn("장비 연결 절차를 알려줘"), True, "compose_answer"))
    assert not needed(finished(turn("구매 승인 정책에서 금액별 승인 단계는 어떻게 되나요?"), False))
    assert not needed(turn("How many devices?", read=()))
    # A document answer ended in plain words, no final-answer tool: none said, checked.
    assert needed(turn("What is the license term?"))
    # What was read answered beside a calculation: mixed, checked.
    mixed = turn("단말 수와 Failed 의미를 설명해 주세요", read=())
    mixed.graph_references = {"failed": {"kind": "project"}}
    mixed.calls = [SimpleNamespace(id="c", question_id="q", status="completed", name="ask")]
    assert needed(mixed)
    # A calculation alone, answered whole: nothing to check.
    alone = turn("단말 수를 알려줘", read=())
    alone.calls = [SimpleNamespace(id="c", question_id="q", status="completed", name="ask")]
    assert not needed(alone)


def _counted(*lookups: str, cites: tuple[str, ...] = (), quotes: tuple[str, ...] = ()):
    """A count its answer composed citing `cites` beside it, the count's own result quoting
    `quotes`; every one of them pinned, and `lookups` the document tools called."""
    asked = turn("트레이더 유형별 수를 알려줘", read=tuple(dict.fromkeys([*cites, *quotes])))
    asked.question_ids, asked.earlier_results = ["q"], {}
    asked.calls = [
        *(SimpleNamespace(id=n, question_id=None, status="completed", name=n) for n in lookups),
        SimpleNamespace(id="c", question_id="q", status="completed", name="ask"),
    ]
    result = {
        "question_id": "q",
        "status": "answered",
        "evidence": [{"document_id": name, "segment": 0, "quote": "q"} for name in quotes],
    }
    asked.messages = [
        {
            "role": "user",
            "content": [
                {"toolResult": {"toolUseId": "c", "content": [{"text": untrusted(result)}]}}
            ],
        }
    ]
    asked.answer_sections = [
        {"text": "네 유형입니다.", "references": [{"id": "q", "kind": "calculation"}]},
        *({"text": "뜻", "references": [{"id": name, "kind": "source"}]} for name in cites),
    ]
    return finished(asked, False, "compose_answer")


def test_a_document_the_calculations_own_result_quotes_is_no_second_request():
    assert not needed(_counted(cites=("guide",), quotes=("guide",)))
    # Another document beside it is, and so is one this turn looked up for itself.
    assert needed(_counted(cites=("guide", "policy"), quotes=("guide",)))
    assert needed(_counted("get_document_evidence", cites=("guide",), quotes=("guide",)))
    assert needed(_counted("search_documents", quotes=("guide",)))


def test_a_document_an_earlier_turn_read_is_checked_only_where_this_answer_cites_it():
    earlier = _counted()
    earlier.source_revisions = {"policy": {"analysis_version": 1}}
    assert not needed(earlier)
    assert needed(_counted(cites=("policy",)))
    # A turn that continues one asked back answers the same question: what it read counts.
    earlier.continuation_of = "turn-before"
    assert needed(earlier)


@pytest.mark.parametrize("status", ["completed", "failed"])
@pytest.mark.parametrize("question_id", ["q", None])
def test_an_answer_not_written_yet_may_cite_any_document_it_can(status, question_id):
    """Whether its sections may be shown as they are written is decided before it cites
    any: wherever the finished answer is checked, the unwritten one may come to be."""
    asked = turn("그 기준에 맞는 곳은 몇 곳인가요?", read=("policy",))
    asked.calls = [
        SimpleNamespace(id="c", question_id=question_id, status=status, name="ask", arguments={})
    ]
    asked.answer_sections, asked.earlier_results = [], {}
    begun = finished(asked, False)
    assert not needed(begun) and needed(begun, unwritten=True)
    begun.answer_sections = [{"text": "기준", "references": [{"id": "policy", "kind": "source"}]}]
    assert needed(begun)
    # Documents alone are shown as they are written, and a count with none to cite is not
    # held back for one.
    assert not needed(finished(turn(), False), unwritten=True)
    alone = turn("몇 곳인가요?", read=())
    alone.calls = [SimpleNamespace(id="c", question_id="q", status="completed", name="ask")]
    assert not needed(finished(alone, False), unwritten=True)


def test_a_failed_second_request_is_still_unfinished_without_a_created_question_id():
    asked = turn("Give me the active and inactive device counts", read=())
    asked.calls = [
        SimpleNamespace(id="a", question_id="q", status="completed", name="ask"),
        SimpleNamespace(id="b", question_id=None, status="failed", name="ask"),
    ]
    assert needed(asked)


def test_related_procedures_are_not_complete_and_an_unknown_reference_is_refused():
    client = Client()
    result = review_coverage(client, "model", turn(), metered=False)
    assert result["state"] == "partial"
    assert "ORIGINAL question" in str(client.calls[0]["system"])
    assert "gold" not in client.calls[0]["messages"][0]["content"][0]["text"]
    with pytest.raises(ValueError, match="unknown reference"):
        review_coverage(Client(["not-read"]), "model", turn(), metered=False)


def item(asked, status, requested=None):
    return {
        "asked": asked,
        "requested": requested or asked,
        "kind": "scope",
        "status": status,
        "references": ["policy"],
    }


def test_only_the_persons_requests_are_covered_never_the_answers_own_caveats():
    """The answer said what it assumed and suggested a narrower follow-up. The judge
    listed confirming that assumption as a request: it is not the person's, so it is
    dropped, and the answer is complete on what they asked."""
    asked = turn("How many devices failed for the blue account?")
    caveat = item("the blue account is customer 1", "uncertain", "Confirm the account mapping")
    client = Client(
        items=[item("How many devices failed for the blue account", "complete"), caveat]
    )
    result = review_coverage(client, "model", asked, metered=False)
    assert result["state"] == "complete"
    assert [r["asked"] for r in result["requirements"]] == [
        "How many devices failed for the blue account"
    ]
    # Quoted with other spacing, case or punctuation, a request is still the person's.
    loose = Client(items=[item("devices  FAILED, for the blue account", "missing")])
    assert review_coverage(loose, "model", asked, metered=False)["state"] == "partial"
    # Nothing quoted from the question: no judgement rather than an invented gap.
    invented = Client(items=[caveat])
    assert "state" not in review_coverage(invented, "model", asked, metered=False)
    assert "never requirements" in str(client.calls[0]["system"])


def test_a_request_the_answer_completes_is_said_by_its_words_alone():
    """Each request took a hundred tokens, complete or not: a question of ten was cut off at
    the review's limit each time, and its answer ended without what it lacked."""
    requests = ["the count", "its share", "the reason", "the source"]
    asked = turn("Give me " + ", ".join(requests) + ".")
    client = Client(
        items=[*(item(words, "complete") for words in requests[:3]), item("the source", "missing")]
    )
    result = review_coverage(client, "model", asked, metered=False)
    assert result["state"] == "partial"
    assert [(r["asked"], r["status"]) for r in result["requirements"]] == [
        ("the source", "missing"),
        ("the count", "complete"),
        ("its share", "complete"),
        ("the reason", "complete"),
    ]
    whole = Client(items=[item(words, "complete") for words in requests])
    assert review_coverage(whole, "model", asked, metered=False)["state"] == "complete"
    unsure = Client(items=[item("the count", "uncertain")])
    assert review_coverage(unsure, "model", asked, metered=False)["state"] == "unverified"


def test_the_answer_is_no_evidence_of_itself():
    """What the final call returned is the answer again: a part taken out of it since was
    read there, and said to be answered."""
    import json

    asked = finished(turn("Give me the count and the reason."), False, "compose_answer")
    asked.calls.append(_asked("q-count", {"status": "answered"}))
    asked.text = "12 were sold."

    def returned(call, text):
        content = [{"text": untrusted({"message": text})}]
        return {
            "role": "user",
            "content": [{"toolResult": {"toolUseId": call, "content": content}}],
        }

    asked.messages = [
        returned("q-count", "sold: 12"),
        returned("compose_answer", "12 were sold. They were cheap."),
    ]
    client = Client(items=[item("the reason", "missing")])
    review_coverage(client, "model", asked, metered=False)
    sent = json.loads(client.calls[0]["messages"][0]["content"][0]["text"])
    assert ["sold: 12" in read["result"] for read in sent["evidence"]] == [True]
    assert "cheap" not in json.dumps(sent)


def test_a_reply_to_an_ask_back_is_the_persons_words_too():
    asked = turn("How many devices failed?")
    choice = {"original_question": "How many devices failed?", "asked": "Which region?"}
    choice["user_clarification"] = {"label": "Northern region", "description": "the north"}
    asked.messages = [{"role": "user", "content": [{"text": untrusted(choice)}]}]
    client = Client(items=[item("Northern region", "missing")])
    assert review_coverage(client, "model", asked, metered=False)["state"] == "partial"


def _asked(question_id: str, result: dict) -> SimpleNamespace:
    return SimpleNamespace(
        id=question_id,
        question_id=question_id,
        status="completed",
        name="ask",
        arguments={"question": question_id},
        result=result,
    )


def test_figures_planned_together_and_answered_apart_are_checked_each():
    # The first calculation planned four services' figures and was refused; the turn
    # then asked two of them apart. The check runs, and is told the four planned.
    planned = [f"{s} 단말 수" for s in "ABCD"]
    owed = turn("모델이 서비스마다 몇 대씩 있는지 비교해 줘", read=())
    owed.calls = [
        _asked("q-all", {"status": "not_answerable", "planned_figures": planned}),
        _asked("q-a", {"status": "answered", "columns": ["A 단말 수"]}),
    ]
    assert needed(owed)
    client = Client(
        items=[
            {
                "asked": "서비스마다 몇 대씩",
                "requested": "C 단말 수",
                "kind": "quantity",
                "status": "missing",
                "references": [],
            }
        ]
    )
    found = review_coverage(client, "m", owed, metered=False)
    assert found["state"] == "partial"
    sent = client.calls[0]["messages"][0]["content"][0]["text"]
    import json

    told = json.loads(sent)["calculations"]
    assert told[0]["planned_figures"] == planned
    assert "planned_figures" not in told[1]
    assert "planned_figures" in client.calls[0]["system"][1]["text"]


def test_an_answer_naming_a_figure_not_computed_is_checked():
    one = turn("모델이 서비스마다 몇 대씩 있는지 비교해 줘", read=())
    one.calls = [
        _asked("q-all", {"status": "answered", "figures_not_computed": ["A 단말 수"]}),
    ]
    assert needed(one)
    one.calls = [_asked("q-all", {"status": "answered"})]
    assert not needed(one)


def test_a_calculation_reading_one_service_of_several_for_a_person_naming_none_is_checked():
    import json

    one = turn("보안 패치 2024년 이전 단말 수", read=())
    one.calls = [_asked("q-b", {"status": "answered"})]
    assert not needed(one)
    result = {"status": "answered", "services_not_read": ["A, C"]}
    one.messages = [
        {
            "role": "user",
            "content": [
                {
                    "toolResult": {
                        "toolUseId": "q-b",
                        "content": [{"text": json.dumps(result)}],
                    }
                }
            ],
        }
    ]
    assert needed(one)
