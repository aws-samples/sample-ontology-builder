"""A guarded registry write (knowledge_version) checks the project's KNOWLEDGE#active in its
own transaction: one item every such write holds while it runs. DynamoDB cancels a
transaction one of whose items another transaction in flight holds (TransactionConflict,
no condition failed), a ConditionCheck's item as any other, and its SDKs do not send it
again (developer guide: transaction conflict handling). An analysis's receipts are written
at once (expansion_intake.RECEIPT_WRITERS), each under that check: they cancelled one
another, the cancellation read as the reviewed state changed (ExpansionConflict), and the
publish's expansion step failed in every round and was deferred (analysis._after_publish),
never run again. A process now sends a project's guarded writes one at a time
(adapters/persistence/expansion_store.py), and a write cancelled for a transaction in flight
elsewhere is sent again; a condition that fails is the conflict it was."""

import threading
from types import SimpleNamespace

import boto3
import pytest
from botocore.exceptions import ClientError
from moto import mock_aws

from adapters.persistence import expansion_store
from adapters.persistence.expansion_store import DynamoExpansionRepository
from application.artifacts import InMemoryArtifactStore
from application.knowledge.expansion_intake import RECEIPT_WRITERS, ExpansionIntake
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import ExpansionConflict
from application.knowledge.identifier_store import InMemoryIdentifierRepository
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository, publish_version
from packages.application.tests.test_expansion_intake import _metrics_snapshot
from packages.application.tests.test_metric_readings import keep_readings

# How long a transaction stays in flight when no other is sent meanwhile (InFlight).
HOLD_S = 0.03


def cancelled(*reasons: str) -> ClientError:
    return ClientError(
        {
            "Error": {"Code": "TransactionCanceledException", "Message": "Transaction cancelled"},
            "CancellationReasons": [{"Code": reason} for reason in reasons],
        },
        "TransactWriteItems",
    )


class InFlight:
    """transact_write_items as DynamoDB runs transactions sent at once: one holding an item
    a transaction in flight holds is cancelled (TransactionConflict at that item, None at the
    others), whatever its action on it; what lands is moto's. Each stays in flight until
    another is sent or HOLD_S passes, so writers sent at once meet as a worker's threads do."""

    def __init__(self, send):
        self.send = send
        self.sent = threading.Condition()
        self.held: list[set[tuple[str, str, str]]] = []
        self.cancelled = 0

    @staticmethod
    def key(action):
        ((kind, body),) = action.items()
        item = body["Item"] if kind == "Put" else body["Key"]
        return body["TableName"], item["PK"], item["SK"]

    def __call__(self, **request):
        keys = [self.key(action) for action in request["TransactItems"]]
        with self.sent:
            busy = set().union(*self.held)
            self.sent.notify_all()
            if busy.intersection(keys):
                self.cancelled += 1
                raise cancelled(*("TransactionConflict" if k in busy else "None" for k in keys))
            mine = set(keys)
            self.held.append(mine)
            self.sent.wait(HOLD_S)
        try:
            return self.send(**request)
        finally:
            with self.sent:
                self.held.remove(mine)


@pytest.fixture
def records(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName="expansion",
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[
                {"AttributeName": key, "AttributeType": "S"} for key in ("PK", "SK")
            ],
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
        )
        yield DynamoExpansionRepository("expansion")


def point(records, version):
    """The active knowledge's pointer, beside the rows (one table: analysis_worker.py)."""
    records._table.put_item(Item={"PK": "PROJECT#p", "SK": "KNOWLEDGE#active", "version": version})


def test_an_analysis_s_receipts_written_at_once_are_each_registered(records, monkeypatch):
    artifacts, knowledge = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    known = _metrics_snapshot(40)
    publish_version(artifacts, knowledge, known, origin="t", applied="approved", replaces=None)
    analysed = known.model_copy(deep=True)
    analysed.version = 2
    # One metric computed otherwise by the new analysis: a decision; the rest receipts.
    analysed.metrics[0] = analysed.metrics[0].model_copy(
        update={
            "proposed": analysed.metrics[0].model_copy(update={"aggregation": "avg"}),
            "proposed_by": "run",
        }
    )
    publish_version(artifacts, knowledge, analysed, origin="run", applied="automatic", replaces=1)
    point(records, 2)
    keep_readings(records, analysed, "run")
    sent = InFlight(records._table.meta.client.transact_write_items)
    monkeypatch.setattr(records._table.meta.client, "transact_write_items", sent)
    registry = ExpansionRegistry(records, artifacts)
    intake = ExpansionIntake(registry, "observe", InMemoryIdentifierRepository(), knowledge)
    assert RECEIPT_WRITERS > 1
    # The publish's expansion step (analysis._after_publish): the ExpansionConflict it ended
    # on in every round, five rounds a run, is not raised.
    [decision], left = intake.register_analysis(analysed, "run", "source")
    assert left == 0
    assert registry.candidate("p", decision).kind == "metric.add"
    rows = records.page("p", "OBSERVATION#", 100)[0]
    assert len([r for r in rows if r.data["observation"]["kind"] == "metric"]) == 39
    assert sent.cancelled == 0


def test_guarded_writes_sent_at_once_from_one_process_never_cancel_one_another(
    records, monkeypatch
):
    point(records, 1)
    sent = InFlight(records._table.meta.client.transact_write_items)
    monkeypatch.setattr(records._table.meta.client, "transact_write_items", sent)
    failed: list[BaseException] = []
    start = threading.Barrier(RECEIPT_WRITERS)

    def write(n):
        start.wait()
        try:
            for i in range(2):
                key = f"r{n}-{i}"
                records.transact("p", {key: None}, {key: {"n": n}}, knowledge_version=1)
        except Exception as error:
            failed.append(error)

    threads = [threading.Thread(target=write, args=(n,)) for n in range(RECEIPT_WRITERS)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert failed == []
    assert sent.cancelled == 0
    assert all(
        records.get("p", f"r{n}-{i}") is not None for n in range(RECEIPT_WRITERS) for i in range(2)
    )
    # Still guarded: the knowledge replaced, a write read against the one before is refused.
    point(records, 2)
    with pytest.raises(ExpansionConflict, match="The reviewed registry state changed"):
        records.transact("p", {"late": None}, {"late": {"n": 0}}, knowledge_version=1)
    assert records.get("p", "late") is None


class Scripted:
    """transact_write_items failing with `errors` in turn, then landing."""

    def __init__(self, *errors: ClientError) -> None:
        self.errors, self.calls = list(errors), 0

    def transact_write_items(self, **request):
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)


def scripted(client: Scripted):
    """The repository over `client`, and the moves of its registry revision (moved)."""
    moves: list[str] = []
    records = object.__new__(DynamoExpansionRepository)
    records._table = SimpleNamespace(
        name="expansion",
        meta=SimpleNamespace(client=client),
        update_item=lambda **request: moves.append(request["Key"]["SK"]),
    )
    return records, moves


def test_a_write_cancelled_for_another_transaction_in_flight_is_sent_again_until_it_lands(
    monkeypatch,
):
    monkeypatch.setattr("random.uniform", lambda *_: 0)
    # Another process's guarded write holding KNOWLEDGE#active (the first action) twice.
    held = cancelled("TransactionConflict", "None")
    client = Scripted(held, held)
    records, moves = scripted(client)
    records.transact("p", {"a": None}, {"a": {"n": 1}}, knowledge_version=3)
    assert client.calls == 3
    assert moves == ["EXPANSION_REVISION"]


@pytest.mark.parametrize(
    ("reasons", "lasting", "raised"),
    [
        # The knowledge replaced, a row changed, or both a condition and another
        # transaction: the conflict it is, at once (its callers read again).
        (["ConditionalCheckFailed", "None"], False, ExpansionConflict),
        (["None", "ConditionalCheckFailed"], False, ExpansionConflict),
        (["TransactionConflict", "ConditionalCheckFailed"], False, ExpansionConflict),
        # Another transaction in flight past every try: still a conflict, said.
        (["TransactionConflict", "None"], True, ExpansionConflict),
        # Neither: the error it is.
        (["None", "ValidationError"], False, ClientError),
    ],
)
def test_a_failed_condition_is_a_conflict_at_once_and_only_a_transaction_in_flight_is_sent_again(
    monkeypatch, caplog, reasons, lasting, raised
):
    monkeypatch.setattr("random.uniform", lambda *_: 0)
    tries = expansion_store.TRANSACTION_TRIES if lasting else 1
    client = Scripted(*[cancelled(*reasons)] * tries)
    records, moves = scripted(client)
    with pytest.raises(raised):
        records.transact("p", {"a": None}, {"a": {"n": 1}}, knowledge_version=3)
    assert client.calls == tries
    assert moves == []
    said = [m for m in caplog.messages if m.startswith("expansion.transaction_conflict")]
    expected = [f"expansion.transaction_conflict project=p attempts={tries}"] if lasting else []
    assert said == expected
