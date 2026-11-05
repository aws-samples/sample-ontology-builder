"""A question's model calls go through the question client (bounded waits, adaptive
retries), and its later paths start only while the worker's time can hold one more."""

from adapters.models import bedrock
from application.analysis.deadlines import WORKER_TIMEOUT_SECONDS
from application.questions import question_runner
from application.settings import Settings
from knoria_api.app import create_app


def test_the_runner_asks_through_the_question_client():
    """As the API assembles it (the worker's and the answerer's: deployed_runner, the
    steward's: its main pass the same client)."""
    app = create_app(Settings(auth_mode="dev"))
    assert app.state.question_runner.model_client is bedrock.question_client


def test_a_later_path_starts_only_while_one_more_call_s_every_try_fits():
    config = bedrock.QUESTION_CONFIG
    attempts = config.retries["total_max_attempts"]
    assert attempts == 3 and "max_attempts" not in config.retries
    one_call = (config.read_timeout + config.connect_timeout) * attempts
    # 30 seconds remain for adaptive backoff and completing the invocation. These
    # transport settings bound attempts, not an arbitrary number of throttling waits.
    assert question_runner.LATER_PATHS_BY + one_call + 30 <= WORKER_TIMEOUT_SECONDS
