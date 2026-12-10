"""The agent's composed answer says the data's dates its tools measured, never its own
(agent_loop.measured_in with data_dates.checked). Synthetic results."""

from types import SimpleNamespace

from application.questions.agent_loop import measured_in
from application.questions.agent_words import untrusted
from core.query.data_dates import checked


def test_the_composed_answer_keeps_only_the_dates_the_tools_measured():
    asked = {
        "status": "answered",
        "answer": {
            "rows": [],
            "notes": [
                {
                    "code": "period.no_data",
                    "params": {"newest": "2025-09-21", "start": "2026-04-21", "end": "2026-10-20"},
                }
            ],
        },
    }
    turn = SimpleNamespace(
        calls=[SimpleNamespace(result=asked), SimpleNamespace(result=None)], messages=[]
    )
    measured = measured_in(turn)
    assert measured == {"2025-09-21"}
    composed = (
        "최근 6개월 주문이 없습니다. 데이터의 최신 구매 주문일은 2025-10-21입니다. "
        "구매 주문 데이터는 2025-09-21까지만 있습니다."
    )
    assert checked(composed, measured) == (
        "최근 6개월 주문이 없습니다. 구매 주문 데이터는 2025-09-21까지만 있습니다."
    )


def test_completed_tool_results_keep_verified_date_explanations_after_call_cleanup():
    result = {
        "status": "not_answerable",
        "notes": [
            {
                "code": "period.no_data",
                "params": {
                    "newest": "2013-12-22",
                    "start": "2026-11-06",
                    "end": "2026-11-12",
                },
            }
        ],
    }
    turn = SimpleNamespace(
        calls=[SimpleNamespace(result=None)],
        messages=[
            {
                "role": "user",
                "content": [
                    {
                        "toolResult": {
                            "toolUseId": "ask-1",
                            "content": [{"text": untrusted(result)}],
                        }
                    }
                ],
            },
            {
                "role": "assistant",
                "content": [{"text": "데이터의 최신 날짜는 2026-11-12입니다."}],
            },
        ],
    )
    answer = (
        "요청한 기간에는 청구 데이터가 없습니다.\n\n"
        "최신 데이터는 2013-12-22까지입니다. 매출이 0원이라는 뜻은 아닙니다.\n\n"
        "총 매출은 모든 청구서의 청구 총액을 합산한 값입니다."
    )
    measured = measured_in(turn)
    assert measured == {"2013-12-22"}
    assert checked(answer, measured) == answer
    # Neither the requested period nor an assistant's claim is a measured data end.
    assert checked("데이터의 최신 날짜는 2026-11-12입니다.", measured) == ""


def test_a_projects_document_definitions_are_read_once_for_a_questions_reads():
    """Once while their source's revision stays the one they were read at (question_runner.
    _definitions_held), again once it moves."""
    from application.questions.question_runner import QuestionRunner

    read = []
    revision = [1]
    runner = QuestionRunner.__new__(QuestionRunner)
    runner.definitions = lambda project: read.append(project) or []
    runner.definitions_revision = lambda _project: revision[0]
    runner._definitions_read = {}
    assert runner._definitions("p") == [] and runner._definitions("p") == []
    assert read == ["p"]
    revision[0] = 2
    assert runner._definitions("p") == [] and runner._definitions("p") == []
    assert read == ["p", "p"]
