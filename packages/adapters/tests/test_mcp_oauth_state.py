import boto3
import pytest
from moto import mock_aws

from adapters.persistence.mcp_oauth import DynamoOAuthState
from application.mcp_oauth.state import Change, Key, MemoryStateStore


@pytest.fixture(params=["memory", "dynamo"])
def store(request, monkeypatch):
    if request.param == "memory":
        yield MemoryStateStore()
        return
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName="mcp-authorization-test",
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[
                {"AttributeName": name, "AttributeType": "S"} for name in ("PK", "SK")
            ],
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
        )
        yield DynamoOAuthState("mcp-authorization-test")


def test_code_consumption_and_audit_are_one_transaction(store):
    code, audit, refresh = Key("CODE#secret-digest"), Key("AUDIT#event"), Key("REFRESH#digest")
    assert store.commit([Change(code, None, {"used": False})])
    observed = store.read(code)
    assert store.commit(
        [
            Change(code, observed.version, {"used": True}),
            Change(refresh, None, {"active": True}),
            Change(audit, None, {"event": "code.exchanged"}),
        ]
    )
    assert not store.commit(
        [
            Change(code, observed.version, {"used": True}),
            Change(Key("REFRESH#replayed"), None, {"active": True}),
            Change(Key("AUDIT#replayed"), None, {"event": "code.exchanged"}),
        ]
    )
    assert store.read(Key("REFRESH#replayed")) is None
    assert store.read(Key("AUDIT#replayed")) is None
    assert store.read(refresh).value == {"active": True}
    assert store.read(audit).value == {"event": "code.exchanged"}


def test_failed_audit_write_does_not_consume_the_code(store):
    code, audit = Key("CODE#digest"), Key("AUDIT#event")
    assert store.commit([Change(code, None, {"used": False}), Change(audit, None, {"old": True})])
    observed = store.read(code)
    assert not store.commit(
        [
            Change(code, observed.version, {"used": True}),
            Change(audit, None, {"event": "code.exchanged"}),
        ]
    )
    assert store.read(code) == observed


def test_reads_cannot_mutate_stored_records_and_removal_checks_version(store):
    key = Key("CONNECTION#one")
    assert store.read(key) is None
    assert store.commit([Change(key, None, {"projects": ["one"]})])
    found = store.read(key)
    found.value["projects"].append("two")
    assert store.read(key).value == {"projects": ["one"]}
    assert not store.commit([Change(key, found.version + 1, None)])
    assert store.commit([Change(key, found.version, None)])
    assert store.read(key) is None


def test_conditions_guard_presence_and_absence_without_writing_either_record(store):
    present, absent, result = Key("CLIENT#directory"), Key("CLIENT#empty"), Key("CLIENT#result")
    assert store.commit([Change(present, None, {"versioned": True})])
    snapshot = store.read(present)
    assert store.commit(
        [
            Change(present, snapshot.version, None, check_only=True),
            Change(absent, None, None, check_only=True),
            Change(result, None, {"accepted": True}),
        ]
    )
    assert store.read(present) == snapshot and store.read(absent) is None
    assert store.commit([Change(absent, None, {"occupied": True})])
    assert not store.commit(
        [
            Change(absent, None, None, check_only=True),
            Change(Key("CLIENT#must-not-write"), None, {"accepted": False}),
        ]
    )
    assert store.read(Key("CLIENT#must-not-write")) is None


@pytest.mark.parametrize(
    ("code", "reasons"),
    [
        ("TransactionConflictException", []),
        ("TransactionCanceledException", [{"Code": "TransactionConflict"}, {"Code": "None"}]),
        ("TransactionCanceledException", [{"Code": "ConditionalCheckFailed"}]),
    ],
)
def test_transaction_contention_is_retryable_but_not_reinterpreted_as_success(code, reasons):
    from types import SimpleNamespace

    from botocore.exceptions import ClientError

    def transact(**_):
        raise ClientError(
            {"Error": {"Code": code}, "CancellationReasons": reasons}, "TransactWriteItems"
        )

    state = object.__new__(DynamoOAuthState)
    state.table = SimpleNamespace(
        name="test", meta=SimpleNamespace(client=SimpleNamespace(transact_write_items=transact))
    )
    assert state.commit([Change(Key("CODE#test"), None, {"used": True})]) is False


@pytest.mark.parametrize(
    ("code", "reasons"),
    [
        ("ThrottlingException", []),
        ("ProvisionedThroughputExceededException", []),
        ("AccessDeniedException", []),
        ("ValidationException", []),
        ("TransactionCanceledException", [{"Code": "ThrottlingError"}]),
        (
            "TransactionCanceledException",
            [{"Code": "TransactionConflict"}, {"Code": "ThrottlingError"}],
        ),
        (
            "TransactionCanceledException",
            [{"Code": "ConditionalCheckFailed"}, {"Code": "AccessDenied"}],
        ),
        ("TransactionCanceledException", [{"Code": "ValidationError"}]),
        ("TransactionCanceledException", []),
    ],
)
def test_operational_failures_are_never_classified_as_contention(code, reasons):
    from types import SimpleNamespace

    from botocore.exceptions import ClientError

    failure = ClientError(
        {"Error": {"Code": code}, "CancellationReasons": reasons}, "TransactWriteItems"
    )

    def transact(**_):
        raise failure

    state = object.__new__(DynamoOAuthState)
    state.table = SimpleNamespace(
        name="test", meta=SimpleNamespace(client=SimpleNamespace(transact_write_items=transact))
    )
    with pytest.raises(ClientError) as caught:
        state.commit([Change(Key("CODE#test"), None, {"used": True})])
    assert caught.value is failure
