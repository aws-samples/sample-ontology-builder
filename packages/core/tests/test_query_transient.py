"""A query that failed for the engine's load (its quota, its capacity, a fault of its own)
is transient and asked again; one that failed for itself is its verdict at once. Athena
says which: an API call's code, a failed query's AthenaError, a stopped one's time spent
queued against running."""

from collections.abc import Callable

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError

from adapters.warehouse import athena as athena_runs
from adapters.warehouse.athena import run_query
from core.analysis import athena
from core.analysis.athena import RETRY_TRIES, AthenaTarget, QueryFailed, QueryResult, retrying

TARGET = AthenaTarget(workgroup="primary", output_location="s3://r/")


class Session:
    def __init__(self, client):
        self.athena = client

    def client(self, name):
        return self.athena


class Ended:
    """A query that started and ended in `status`, its `statistics` as Athena reports them."""

    def __init__(self, status, statistics=None, start_error=None):
        self.status, self.statistics, self.start_error = status, statistics or {}, start_error
        self.stopped = False

    def start_query_execution(self, **_):
        if self.start_error:
            raise self.start_error
        return {"QueryExecutionId": "q1"}

    def get_query_execution(self, QueryExecutionId):
        return {"QueryExecution": {"Status": self.status, "Statistics": self.statistics}}

    def stop_query_execution(self, QueryExecutionId):
        self.stopped = True


def failure(client, **options) -> QueryFailed:
    with pytest.raises(QueryFailed) as raised:
        run_query(Session(client), TARGET, "SELECT 1", poll_s=0, **options)
    return raised.value


def failed(reason, error=None) -> Ended:
    status = {"State": "FAILED", "StateChangeReason": reason}
    return Ended({**status, "AthenaError": error} if error else status)


def test_a_query_athena_says_failed_for_itself_is_not_transient():
    user = {"ErrorCategory": 2, "ErrorType": 1001, "Retryable": False}
    assert not failure(failed("NUMERIC_VALUE_OUT_OF_RANGE: Value out of range", user)).transient
    assert not failure(failed("SYNTAX_ERROR: line 1:8", {"ErrorCategory": 3})).transient


@pytest.mark.parametrize(
    "error",
    [
        {"ErrorCategory": 1, "ErrorType": 401, "Retryable": False},  # SYSTEM
        {"ErrorCategory": 3, "ErrorType": 999, "Retryable": True},
    ],
)
def test_a_query_athena_says_failed_for_the_engine_or_may_be_retried_is_transient(error):
    assert failure(failed("INTERNAL_ERROR_QUERY_ENGINE", error)).transient


def test_a_query_whose_reason_says_the_engine_turned_it_away_is_transient():
    # The reason alone, with no AthenaError (a Trino engine, or an older API answer).
    assert failure(failed("QUERY_QUEUE_FULL: Too many queued queries")).transient
    assert failure(failed("TOO_MANY_REQUESTS: Rate exceeded")).transient


@pytest.mark.parametrize(
    ("error", "transient"),
    [
        (ClientError({"Error": {"Code": "TooManyRequestsException"}}, "Start"), True),
        (
            ClientError(
                {
                    "Error": {"Code": "InternalServerException"},
                    "ResponseMetadata": {"HTTPStatusCode": 500},
                },
                "Start",
            ),
            True,
        ),
        (EndpointConnectionError(endpoint_url="https://athena"), True),
        (ClientError({"Error": {"Code": "InvalidRequestException"}}, "Start"), False),
        (ClientError({"Error": {"Code": "AccessDeniedException"}}, "Start"), False),
    ],
)
def test_a_query_that_did_not_start_is_transient_when_athena_refused_it_for_now(error, transient):
    got = failure(Ended({}, start_error=error))
    assert "did not start" in str(got) and got.transient is transient


def test_a_query_stopped_at_its_time_is_transient_when_it_spent_most_of_it_queued(monkeypatch):
    clock = iter(range(0, 10_000, 100))
    monkeypatch.setattr(athena_runs, "_now", lambda: next(clock))
    monkeypatch.setattr(athena_runs, "_sleep", lambda seconds: None)

    queued = Ended({"State": "QUEUED"})
    assert failure(queued, timeout_s=150).transient and queued.stopped
    waited = Ended(
        {"State": "RUNNING"},
        {"QueryQueueTimeInMillis": 120_000, "EngineExecutionTimeInMillis": 30_000},
    )
    assert failure(waited, timeout_s=150).transient
    # Most of its time running: the query itself is that long, and would be again.
    ran = Ended(
        {"State": "RUNNING"},
        {"QueryQueueTimeInMillis": 30_000, "EngineExecutionTimeInMillis": 120_000},
    )
    got = failure(ran, timeout_s=150)
    assert "timed out" in str(got) and not got.transient


def test_a_query_stopped_at_its_scan_cap_is_not_transient():
    running = Ended({"State": "RUNNING"}, {"DataScannedInBytes": 11 * 1024**3})
    assert not failure(running, max_scanned_bytes=10 * 1024**3).transient


def test_a_failure_carried_as_words_is_read_by_them_unless_its_kind_is_said():
    assert QueryFailed("TOO_MANY_REQUESTS: rate exceeded").transient
    assert not QueryFailed("COLUMN_NOT_FOUND: line 1:8").transient
    assert QueryFailed("query timed out after 240s", transient=True).transient
    assert not QueryFailed("ThrottlingException", transient=False).transient


class Answers:
    """A query failing with `failures` in turn, then answering."""

    def __init__(self, *failures):
        self.failures, self.asked = list(failures), 0

    def __call__(self, sql):
        self.asked += 1
        if self.failures:
            raise self.failures.pop(0)
        return QueryResult(["n"], [["1"]], 0)


@pytest.fixture
def waits(monkeypatch):
    waited: list[float] = []
    monkeypatch.setattr(athena, "_sleep", waited.append)
    return waited


def test_a_transient_failure_is_asked_again_after_growing_waits_and_answers(waits):
    query = Answers(QueryFailed("x", transient=True), QueryFailed("x", transient=True))

    assert retrying(query)("SELECT 1").rows == [["1"]]
    assert query.asked == 3
    # A second, then two, each cut by up to half at random.
    assert 0.5 <= waits[0] <= 1 and 1 <= waits[1] <= 2


def test_a_failure_of_the_query_itself_is_raised_at_once(waits):
    query = Answers(QueryFailed("SYNTAX_ERROR", transient=False))

    with pytest.raises(QueryFailed, match="SYNTAX_ERROR"):
        retrying(query)("SELECT 1")
    assert query.asked == 1 and waits == []


def test_a_query_still_turned_away_after_its_tries_raises_the_last_refusal(waits):
    query = Answers(*(QueryFailed(f"busy {n}", transient=True) for n in range(RETRY_TRIES)))

    with pytest.raises(QueryFailed, match=f"busy {RETRY_TRIES - 1}"):
        retrying(query)("SELECT 1")
    assert query.asked == RETRY_TRIES and len(waits) == RETRY_TRIES - 1


class Wire:
    """A real botocore Athena client (its default retries) whose requests are answered
    here, after the SDK built them (its token filled) and before they leave, inside its
    retries: `answers` per operation, in turn, each (HTTP status, body)."""

    def __init__(self, monkeypatch, **answers):
        import json

        import boto3
        from botocore.awsrequest import AWSResponse

        monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
        monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
        monkeypatch.delenv("AWS_PROFILE", raising=False)
        # The SDK's own waits between its retries: counted, not slept.
        self.sdk_waits: list[float] = []
        monkeypatch.setattr("botocore.endpoint.time.sleep", self.sdk_waits.append)
        self.client = boto3.Session(region_name="ap-northeast-2").client("athena")
        self.sent: list[tuple[str, dict]] = []

        class Body:
            def __init__(self, raw):
                self.raw = raw

            def stream(self, **_):
                yield self.raw

        def send(request, event_name, **_):
            operation = event_name.rsplit(".", 1)[-1]
            self.sent.append((operation, json.loads(request.body or b"{}")))
            # The last answer stands for every later send.
            turn = answers[operation]
            status, body = turn.pop(0) if len(turn) > 1 else turn[0]
            return AWSResponse(request.url, status, {}, Body(json.dumps(body).encode()))

        self.client.meta.events.register("before-send.athena", send)

    def tokens(self) -> list[str]:
        return [body["ClientRequestToken"] for op, body in self.sent if op == "StartQueryExecution"]


STARTED = (200, {"QueryExecutionId": "q1"})
SERVER_FAULT = (500, {"__type": "InternalServerException", "message": "internal"})
RESULT = (
    200,
    {
        "ResultSet": {
            "ResultSetMetadata": {"ColumnInfo": [{"Name": "n"}]},
            "Rows": [{"Data": [{"VarCharValue": "n"}]}, {"Data": [{"VarCharValue": "1"}]}],
        }
    },
)


def execution(state, **status):
    return (200, {"QueryExecution": {"Status": {"State": state, **status}, "Statistics": {}}})


def asked(wire: Wire) -> Callable:
    session = type("S", (), {"client": lambda self, name: wire.client})()
    return retrying(lambda sql: run_query(session, TARGET, sql, poll_s=0))


def test_a_start_the_server_faulted_on_is_asked_again_by_the_sdk_with_one_token(monkeypatch, waits):
    wire = Wire(
        monkeypatch,
        StartQueryExecution=[SERVER_FAULT, SERVER_FAULT, STARTED],
        GetQueryExecution=[execution("SUCCEEDED")],
        GetQueryResults=[RESULT],
    )

    assert asked(wire)("SELECT 1").rows == [["1"]]
    # Three sends, one token: had the first started a query, the others return it.
    tokens = wire.tokens()
    assert len(tokens) == 3 and len(set(tokens)) == 1 and len(tokens[0]) >= 32


def test_a_start_refused_past_the_sdks_tries_is_not_started_again_by_retrying(monkeypatch, waits):
    wire = Wire(monkeypatch, StartQueryExecution=[SERVER_FAULT])

    with pytest.raises(QueryFailed, match="did not start") as raised:
        asked(wire)("SELECT 1")
    assert raised.value.transient and raised.value.asked_again
    # The SDK asked again, with its one token; retrying did not start another.
    assert len(wire.tokens()) > 1 and len(set(wire.tokens())) == 1 and waits == []


def test_a_query_that_could_not_be_looked_at_is_not_started_again(monkeypatch, waits):
    # It may still be running: a new start would run it twice.
    wire = Wire(monkeypatch, StartQueryExecution=[STARTED], GetQueryExecution=[SERVER_FAULT])

    with pytest.raises(QueryFailed, match="could not be looked at") as raised:
        asked(wire)("SELECT 1")
    assert raised.value.transient and raised.value.asked_again
    assert len(wire.tokens()) == 1


def test_a_query_that_started_and_failed_for_the_engine_is_started_again_anew(monkeypatch, waits):
    system = {"ErrorCategory": 1, "ErrorType": 401, "Retryable": True}
    wire = Wire(
        monkeypatch,
        StartQueryExecution=[STARTED],
        GetQueryExecution=[
            execution("FAILED", StateChangeReason="INTERNAL_ERROR", AthenaError=system),
            execution("SUCCEEDED"),
        ],
        GetQueryResults=[RESULT],
    )

    assert asked(wire)("SELECT 1").rows == [["1"]]
    # A new token: the first one would hand back the failed execution.
    tokens = wire.tokens()
    assert len(tokens) == 2 and tokens[0] != tokens[1]


def test_a_query_stopped_at_its_time_is_not_asked_again_now(waits):
    query = Answers(QueryFailed("query timed out after 240s", transient=True, asked_again=True))

    with pytest.raises(QueryFailed, match="timed out"):
        retrying(query)("SELECT 1")
    assert query.asked == 1 and waits == []
