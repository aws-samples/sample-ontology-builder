"""A question's model calls go through the question client (bounded waits, adaptive
retries), and its later paths start only while the worker's time can hold one more."""

from knoria_api import question_runner
from knoria_api.deadlines import WORKER_TIMEOUT_SECONDS
from knoria_api.question_runner import QuestionRunner
from knoria_core import bedrock


def test_the_runner_asks_through_the_question_client():
    assert QuestionRunner.__dataclass_fields__["model_client"].default is bedrock.question_client


def test_a_later_path_starts_only_while_one_more_call_s_every_try_fits():
    config = bedrock.QUESTION_CONFIG
    one_call = config.read_timeout * config.retries["max_attempts"]
    assert question_runner.LATER_PATHS_BY + one_call + 60 <= WORKER_TIMEOUT_SECONDS
