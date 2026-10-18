"""Cases answered at once write under one check of the run's lease; a transaction
conflict between them is retried, a failed condition is not (adapters/persistence/
evaluation_runs.py: _transaction)."""

import pytest
from botocore.exceptions import ClientError

from adapters.persistence import evaluation_runs
from application.knowledge.evaluation_store import EvaluationConflict


def failure(code: str) -> ClientError:
    return ClientError(
        {
            "Error": {"Code": "TransactionCanceledException", "Message": code},
            "CancellationReasons": [{"Code": "None"}, {"Code": code}],
        },
        "TransactWriteItems",
    )


class Client:
    def __init__(self, *errors: ClientError) -> None:
        self.errors, self.calls = list(errors), 0

    def transact_write_items(self, **kwargs):
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)


def store(client: Client):
    repo = object.__new__(evaluation_runs.EvaluationRunStorage)
    repo._table = type("T", (), {"meta": type("M", (), {"client": client})()})()
    return repo


def test_a_transaction_conflict_is_retried_until_it_lands(monkeypatch):
    monkeypatch.setattr(evaluation_runs.time, "sleep", lambda _: None)
    client = Client(failure("TransactionConflict"), failure("TransactionConflict"))
    store(client)._transaction([{}])
    assert client.calls == 3


def test_a_failed_condition_is_a_conflict_at_once_and_a_lasting_conflict_is_raised(monkeypatch):
    monkeypatch.setattr(evaluation_runs.time, "sleep", lambda _: None)
    lost = Client(failure("ConditionalCheckFailed"))
    with pytest.raises(EvaluationConflict):
        store(lost)._transaction([{}])
    assert lost.calls == 1
    stuck = Client(*[failure("TransactionConflict")] * evaluation_runs.TRANSACTION_TRIES)
    with pytest.raises(ClientError):
        store(stuck)._transaction([{}])
    assert stuck.calls == evaluation_runs.TRANSACTION_TRIES
