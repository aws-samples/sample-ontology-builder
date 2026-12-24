from application.questions.agent_choices import asked_back, grounds, taught_term
from application.questions.agent_loop import person_asked
from application.questions.agent_words import untrusted
from application.questions.question_intake import ClarificationReply


def read(*results):
    return [
        {
            "role": "user",
            "content": [
                {"toolResult": {"toolUseId": f"r{i}", "content": [{"text": untrusted(result)}]}}
                for i, result in enumerate(results)
            ],
        }
    ]


METRICS = {
    "metrics": [
        {
            "id": "dw.devices.charge_cycles",
            "label": "평균 충전 사이클",
            "table": "dw.devices",
            "definition_tool": "get_metric",
        }
    ],
    "terms": [{"term": "헤비 유저", "meaning": "주 5회 이상 접속", "synonyms": []}],
}
DEFINITION = {
    "definition": {
        "id": "dw.devices.battery_health",
        "label": "평균 배터리 건강도",
        "table": "dw.devices",
        "target_column": "health",
    }
}
DESCRIBED = {"concepts": [{"name": "Device", "label": "디바이스", "description": ""}]}
DOCUMENTS = {"documents": [{"id": "document-1", "name": "정책.pdf", "media_type": "pdf"}]}
SEARCHED = {"matches": [{"document_id": "document-2", "document_name": "약관.pdf"}]}


def choice(*refs, kind="term", labels=None):
    return {
        "kind": kind,
        "term": "사용 기간",
        "question": "어느 것을 말씀하시나요?",
        "options": [
            {"label": (labels or [f"후보 {i}" for i in range(len(refs))])[i], "description": "뜻"}
            | {"ref": ref}
            for i, ref in enumerate(refs)
        ],
    }


def test_every_kind_a_tool_result_names_is_a_ground():
    found = grounds(read(METRICS, DEFINITION, DESCRIBED, DOCUMENTS, SEARCHED))
    assert {ref: g.kind for ref, g in found.items()} == {
        "dw.devices.charge_cycles": "metric",
        "헤비 유저": "term",
        "dw.devices.battery_health": "metric",
        "Device": "concept",
        "document-1": "document",
        "document-2": "document",
    }
    assert (
        found["dw.devices.battery_health"].table,
        found["dw.devices.battery_health"].column,
    ) == (
        "dw.devices",
        "health",
    )
    # A table's id is a name the agent read, not a candidate meaning.
    assert grounds(read({"tables": [{"id": "dw.devices", "label": "디바이스"}]})) == {}


def test_an_option_must_stand_for_what_this_turn_read():
    messages = read(METRICS, DEFINITION)
    asked = asked_back(
        choice("dw.devices.charge_cycles", "dw.devices.battery_health"), messages, ["document:d9"]
    )
    assert not isinstance(asked, str)
    clarification, choices = asked
    assert clarification.kind == "term" and [o.label for o in clarification.options] == [
        "후보 0",
        "후보 1",
    ]
    assert all(not o.refers for o in clarification.options)  # no id reaches the screen
    assert [c.ref for c in choices] == ["dw.devices.charge_cycles", "dw.devices.battery_health"]
    invented = asked_back(choice("dw.devices.charge_cycles", "dw.devices.usage_days"), messages, [])
    assert isinstance(invented, str) and "dw.devices.usage_days" in invented
    assert isinstance(asked_back(choice("dw.devices.charge_cycles"), messages, []), str)  # one
    same = choice("dw.devices.charge_cycles", "헤비 유저", labels=["같은 말", "같은 말 "])
    assert isinstance(asked_back(same, messages, []), str)
    assert isinstance(asked_back({"question": "?"}, messages, []), str)


def test_only_a_terms_answer_teaches_a_word():
    asked = asked_back(
        choice("dw.devices.battery_health", "헤비 유저"), read(METRICS, DEFINITION), []
    )
    assert not isinstance(asked, str)
    clarification, choices = asked
    picked = taught_term(
        clarification, choices, ClarificationReply(option=0), source="s", added_by="alice"
    )
    assert picked is not None and picked.term == "사용 기간"
    assert [(r.table, r.column) for r in picked.refers] == [("dw.devices", "health")]
    term = taught_term(
        clarification, choices, ClarificationReply(option=1), source="s", added_by="alice"
    )
    assert term is not None and term.refers == []
    words = taught_term(
        clarification, choices, ClarificationReply(text="충전 횟수"), source="s", added_by="a"
    )
    assert words is not None and words.meaning == "충전 횟수"
    item = clarification.model_copy(update={"kind": "choice"})
    assert (
        taught_term(item, choices, ClarificationReply(option=0), source="s", added_by="a") is None
    )


def test_a_split_parts_clarification_is_the_persons_to_answer():
    card = {"term": "그 게임", "question": "어느 게임인가요?", "options": []}
    assert person_asked({"status": "needs_clarification", "clarification": card}) == card
    split = {
        "status": "split",
        "part_results": [
            {"status": "answered"},
            {"status": "needs_clarification", "clarification": card},
        ],
    }
    assert person_asked(split) == card
    assert person_asked({"status": "split", "part_results": [{"status": "answered"}]}) is None
    assert person_asked({"status": "answered"}) is None
