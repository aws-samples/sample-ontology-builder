"""The agent's composed answer says the data's dates its tools measured, never its own
(agent_loop.measured_in with data_dates.checked). Synthetic results."""

from types import SimpleNamespace

from application.questions.agent_loop import measured_in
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
    turn = SimpleNamespace(calls=[SimpleNamespace(result=asked), SimpleNamespace(result=None)])
    measured = measured_in(turn)
    assert measured == {"2025-09-21"}
    composed = (
        "최근 6개월 주문이 없습니다. 데이터의 최신 구매 주문일은 2025-10-21입니다. "
        "구매 주문 데이터는 2025-09-21까지만 있습니다."
    )
    assert checked(composed, measured) == (
        "최근 6개월 주문이 없습니다. 구매 주문 데이터는 2025-09-21까지만 있습니다."
    )


def test_a_projects_document_definitions_are_read_once_for_a_questions_reads():
    from application.questions.question_runner import QuestionRunner

    read = []
    runner = QuestionRunner.__new__(QuestionRunner)
    runner.definitions = lambda project: read.append(project) or []
    runner._definitions_read = {}
    assert runner._definitions("p") == [] and runner._definitions("p") == []
    assert read == ["p"]
