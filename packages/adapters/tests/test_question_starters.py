import json

from adapters.execution import question_starters
from application.questions.question_starters import InlineQuestionStarter


def test_a_worker_is_woken_without_waiting_and_told_the_project_alone(monkeypatch):
    calls = []

    class Client:
        def invoke(self, **request):
            calls.append(request)

    monkeypatch.setattr(question_starters.boto3, "client", lambda name: Client())
    question_starters.LambdaQuestionStarter("chat-questions").wake("p")
    [call] = calls
    assert (call["FunctionName"], call["InvocationType"]) == ("chat-questions", "Event")
    assert json.loads(call["Payload"]) == {"action": "wake", "project_id": "p"}


def test_a_worker_is_begun_on_a_turn_without_waiting_and_told_its_id_alone(monkeypatch):
    calls = []

    class Client:
        def invoke(self, **request):
            calls.append(request)

    monkeypatch.setattr(question_starters.boto3, "client", lambda name: Client())
    assert question_starters.LambdaQuestionStarter("chat-questions").ahead("p", "t") is True
    [call] = calls
    assert (call["FunctionName"], call["InvocationType"]) == ("chat-questions", "Event")
    assert json.loads(call["Payload"]) == {"action": "ahead", "project_id": "p", "turn_id": "t"}


def test_a_starter_that_answers_in_its_own_process_has_nothing_to_wake():
    InlineQuestionStarter(runner=None).wake("p")
