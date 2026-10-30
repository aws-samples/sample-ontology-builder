import json
from datetime import UTC, datetime

import pytest

from application.questions.answer_wording import AnswerTranslator, answer_texts
from application.questions.question_store import Question
from core.documents.evidence import DocumentEvidence
from core.query.answer import Answer


def question():
    return Question(
        id="q",
        project_id="p",
        question="How many active vendors?",
        asked_by="u",
        asked_at=datetime.now(UTC),
        status="answered",
        answer=Answer(
            question="How many active vendors?",
            status="answered",
            knowledge_version=5,
            message=(
                'I used "active 공급업체" (unapproved): 활성 여부 = true '
                "in the last 180 days, by order_date."
            ),
            rows=[["79"]],
            columns=["vendors"],
            sql="SELECT count(*) FROM vendors",
            evidence=[
                DocumentEvidence(
                    document_id="d",
                    document="policy.html",
                    kind="definition",
                    text="활성 공급업체는 최근 6개월 내 주문이 있어야 한다.",
                    quote="An active vendor has orders.",
                    segment=5,
                    about="active vendor",
                )
            ],
        ),
    )


class Model:
    def __init__(self, change=lambda items: items):
        self.calls = []
        self.change = change

    def converse(self, **request):
        assert "temperature" not in request["inferenceConfig"]
        data = json.loads(request["messages"][0]["content"][0]["text"])
        self.calls.append(data)
        items = [
            {
                **item,
                "text": item["text"]
                .replace("공급업체", "vendor")
                .replace("활성 여부", "active flag"),
            }
            for item in data["items"]
        ]
        return {
            "output": {
                "message": {
                    "content": [
                        {
                            "toolUse": {
                                "name": "translate_answer",
                                "input": {"items": self.change(items)},
                            }
                        }
                    ]
                }
            }
        }


def test_translates_only_visible_prose_preserves_values_and_caches_by_content_and_language():
    model = Model()
    service = AnswerTranslator(lambda: model, "test")
    q = question()
    original = q.model_dump()
    result = service(q, "en")
    assert "active vendor" in result.translated["message"]
    assert "unapproved" in result.translated["message"]
    assert "true in the last 180 days, by order_date" in result.translated["message"]
    assert q.model_dump() == original
    payload = str(model.calls)
    assert (
        "SELECT" not in payload
        and "79" not in payload
        and "An active vendor has orders." not in payload
    )
    service(q, "en")
    assert len(model.calls) == 1
    # Neither a client mutating a returned object nor new content can corrupt cached prose.
    result.translated["message"] = "changed by caller"
    assert service(q, "en").translated["message"] != "changed by caller"
    service(q, "ja")
    assert len(model.calls) == 2
    q.answer.message += " Updated."
    service(q, "en")
    assert len(model.calls) == 3


@pytest.mark.parametrize(
    "change",
    [
        lambda items: items[:-1],
        lambda items: [*items, items[0]],
        lambda items: [{**item, "text": item["text"].replace("⟦p0⟧", "180")} for item in items],
        lambda items: [{**item, "text": item["text"] + " 999"} for item in items],
    ],
)
def test_invalid_or_changed_numeric_output_is_never_used_or_cached(change):
    model = Model(change)
    service = AnswerTranslator(lambda: model, "test")
    with pytest.raises(ValueError):
        service(question(), "en")
    assert not service.cache


def test_withheld_answer_never_reaches_model():
    model = Model()
    service = AnswerTranslator(lambda: model, "test")
    q = question().model_copy(update={"withheld": "access.narrowed"})
    assert answer_texts(q) == {}
    assert service(q, "en").translated == {}
    assert model.calls == []


def test_value_changing_output_is_retried_once_before_any_translation_is_used():
    attempts = 0

    def first_incomplete(items):
        nonlocal attempts
        attempts += 1
        return items[:-1] if attempts == 1 else items

    model = Model(first_incomplete)
    service = AnswerTranslator(lambda: model, "test")
    result = service(question(), "ja")
    assert len(model.calls) == 2
    assert set(result.translated) == set(result.original)
    assert "180" in result.translated["message"]
    service(question(), "ja")
    assert len(model.calls) == 2


@pytest.mark.parametrize(
    ("source_language", "target_language", "source_label", "target_label"),
    [
        ("ko", "en", "자료 기준 · 미승인", "Source-based · not approved"),
        ("en", "ja", "Source-based · not approved", "資料に基づく · 未承認"),
        ("ja", "ko", "資料に基づく · 未承認", "자료 기준 · 미승인"),
    ],
)
def test_canonical_source_approval_marker_reaches_translation_and_keeps_original_fallback(
    source_language, target_language, source_label, target_label
):
    from application.questions.answer_grounding import AnswerSection, rendered

    q = question()
    q.answer.message = rendered(
        [AnswerSection(text="Wi-Fi is allowed.", kinds=["source"], references=[{"id": "doc"}])],
        source_language,
    )
    q.answer.reason_shown = ""
    q.answer.evidence = []
    original = q.model_dump()
    model = Model(
        lambda items: [
            {**item, "text": item["text"].replace(source_label, target_label)} for item in items
        ]
    )
    result = AnswerTranslator(lambda: model, "test")(q, target_language)
    assert model.calls[0]["items"][0]["text"].startswith(f"**{source_label}**")
    assert result.original["message"] == q.answer.message
    assert result.translated["message"].startswith(f"**{target_label}**")
    assert result.translated["message"].count(target_label) == 1
    assert q.model_dump() == original
