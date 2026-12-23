"""The model's answer for a batch of items' words in other languages (knowledge/translate.py):
read through its tool, kept to what was asked, asked once more when out of shape."""

import json

import pytest

from core.analysis import interpret
from core.knowledge.forms import Item
from core.knowledge.labels import NAME_LENGTH
from core.knowledge.translate import request, system, tool_spec, translate

COLUMN = Item("column", "dw.sales.amt", "결제 금액", "결제 한 건의 금액(원)", ("금액",), {}, "매출")
RELATION = Item("relation", "user>country:dw.users.cd", "국가", "", (), {})


def answered(items) -> dict:
    return {
        "usage": {"inputTokens": 120, "outputTokens": 40},
        "stopReason": "tool_use",
        "output": {"message": {"content": [{"toolUse": {"input": {"items": items}}}]}},
    }


def test_the_request_says_each_items_words_fields_and_languages_and_keeps_ids():
    said = request([(COLUMN, ["en", "ja"]), (RELATION, ["en"])], "ko")
    assert said["base_language"] == "Korean"
    first, second = said["items"]
    assert first == {
        "ref": "i0",
        "kind": "column",
        "identifier": "dw.sales.amt",
        "part_of": "매출",
        "fields": ["label", "description", "synonyms"],
        "label": "결제 금액",
        "description": "결제 한 건의 금액(원)",
        "synonyms": ["금액"],
        "languages": ["en", "ja"],
    }
    assert second["fields"] == ["label"] and "description" not in second
    assert "never translated" in system()
    assert tool_spec()["toolSpec"]["name"] == "record_forms"


def test_an_answer_is_kept_to_the_items_and_languages_asked():
    sent = []

    def invoke(payload):
        sent.append(payload)
        return answered(
            [
                {
                    "ref": "i0",
                    "forms": {
                        "en": {
                            "label": "Payment amount",
                            "description": "Amount per payment (KRW)",
                            "synonyms": ["amount"],
                        },
                        "zh": {"label": "支付金额"},
                    },
                },
                {"ref": "i9", "forms": {"en": {"label": "nothing asked"}}},
            ]
        )

    batch = translate([(COLUMN, ["en"])], "ko", invoke)
    assert batch.error == "" and len(sent) == 1
    [form] = batch.forms
    assert (form.id, form.lang, form.label, form.synonyms) == (
        "dw.sales.amt",
        "en",
        "Payment amount",
        ("amount",),
    )
    assert form.basis == COLUMN.basis
    assert batch.tokens["input"] == 120


def test_an_answer_out_of_shape_is_asked_once_more_with_why():
    answers = iter(
        [
            {"output": {"message": {"content": [{"text": "here you go"}]}}},
            answered(
                [
                    {
                        "ref": "i0",
                        "forms": {
                            "ja": {"label": "決済金額", "description": "決済1件の金額(ウォン)"}
                        },
                    }
                ]
            ),
        ]
    )
    sent = []

    def invoke(payload):
        sent.append(payload)
        return next(answers)

    batch = translate([(COLUMN, ["ja"])], "ko", invoke)
    assert [f.label for f in batch.forms] == ["決済金額"]
    assert "did not answer with the tool" in sent[1]["previous_answer_was_not_used"]


def test_a_model_that_fails_twice_gives_no_forms_and_says_why():
    def invoke(payload):
        raise TimeoutError("read timed out")

    batch = translate([(COLUMN, ["en"])], "ko", invoke)
    assert batch.forms == [] and "read timed out" in batch.error


@pytest.mark.parametrize(
    ("bad", "reason"),
    [
        (
            {"label": "The amount a user paid in thirty days.", "description": "Amount"},
            "not a sentence",
        ),
        ({"label": "Amount " * 9, "description": "Amount"}, "at most 60 characters"),
        ({"label": "", "description": "Amount"}, "label is required"),
        ({"label": "Payment", "description": " "}, "description is required"),
    ],
)
def test_invalid_forms_are_retried_without_rewriting_valid_languages(bad, reason):
    sent = []

    def invoke(payload):
        sent.append(payload)
        if len(sent) == 1:
            return answered(
                [
                    {
                        "ref": "i0",
                        "forms": {
                            "en": bad,
                            "ja": {"label": "決済金額", "description": "決済1件の金額"},
                        },
                    }
                ]
            )
        assert payload["items"][0]["languages"] == ["en"]
        assert reason in payload["previous_answer_was_not_used"]
        assert payload["translation_rules"]["label_max_characters"] == NAME_LENGTH
        return answered(
            [
                {
                    "ref": "i0",
                    "forms": {
                        "en": {
                            "label": "30-day VAT payments",
                            "description": "Payment amount per transaction",
                        },
                    },
                }
            ]
        )

    batch = translate([(COLUMN, ["en", "ja"])], "ko", invoke)
    assert len(sent) == 2 and not batch.error
    assert {g.lang: g.label for g in batch.forms} == {
        "ja": "決済金額",
        "en": "30-day VAT payments",
    }
    assert batch.tokens["input"] == 240
    assert batch.tokens["output"] == 80


def test_an_omitted_item_is_retried_and_good_forms_survive_a_second_failure():
    sent = []

    def invoke(payload):
        sent.append(payload)
        if len(sent) == 1:
            return answered(
                [
                    {
                        "ref": "i0",
                        "forms": {
                            "en": {"label": "Amount", "description": "Payment amount"},
                        },
                    }
                ]
            )
        assert len(payload["items"]) == 1
        assert payload["items"][0]["identifier"] == RELATION.id
        return answered([])

    batch = translate([(COLUMN, ["en"]), (RELATION, ["en"])], "ko", invoke)
    assert len(sent) == 2
    assert [form.id for form in batch.forms] == [COLUMN.id]
    assert "expected exactly one form" in batch.error


def test_an_analysis_writes_its_words_in_the_projects_base_language():
    # Korean's request is the one it was.
    assert interpret.system_for("ko") == interpret.system()
    assert interpret.tool_spec("ko") == interpret.tool_spec()
    english = interpret.system_for("en")
    assert "descriptions in English." in english and "2-5 English" in english
    schema = json.dumps(interpret.tool_spec("ja"), ensure_ascii=False)
    assert "한국어" not in schema and "일본어" in schema


def test_an_english_name_longer_than_its_korean_base_is_kept_in_one_call():
    """English runs about twice a Korean name's characters (누적 VAT 결제액, 48 in English):
    a name, not a sentence, is kept without a retry (labels.NAME_LENGTH)."""
    sent = []

    def invoke(payload):
        sent.append(payload)
        return answered(
            [
                {
                    "ref": "i0",
                    "forms": {
                        "en": {
                            "label": "Thirty-day cumulative VAT-applied payment amount",
                            "description": "Payment amount per transaction",
                        }
                    },
                }
            ]
        )

    batch = translate([(COLUMN, ["en"])], "ko", invoke)
    assert len(sent) == 1 and not batch.error
    assert [f.label for f in batch.forms] == ["Thirty-day cumulative VAT-applied payment amount"]


def test_languages_are_asked_in_the_order_the_answers_form_writes_them() -> None:
    """The answer's map is closed to the languages in the schema's order (forced_tool), and a
    structured answer cannot go back to a key it passed: asked for English, then Korean, from
    Japanese, it wrote English and left Korean out every time (2026-12-24)."""
    schema = tool_spec()["toolSpec"]["inputSchema"]["json"]
    names = schema["$defs"]["TranslatedItem"]["properties"]["forms"]["propertyNames"]["enum"]
    asked = request([(COLUMN, ["en", "ko"])], "ja")["items"][0]["languages"]
    assert asked == [name for name in names if name in {"ko", "en"}] == ["ko", "en"]
