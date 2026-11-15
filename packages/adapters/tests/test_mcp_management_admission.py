from types import SimpleNamespace

import boto3
import pytest
from botocore.exceptions import ClientError
from moto import mock_aws

from adapters.mcp_management import McpManagement
from adapters.mcp_management_admission import DynamoManagementAdmission, MemoryManagementAdmission
from application.mcp_oauth.connections import AuditContext
from application.mcp_oauth.management import ManagementBusy, ManagementUnavailable


@pytest.fixture(params=["memory", "dynamo"])
def gates(request, monkeypatch):
    now = [1000]
    if request.param == "memory":
        gate = MemoryManagementAdmission(lambda: now[0])
        yield gate, gate, now
        return
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName="api-main",
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[
                {"AttributeName": key, "AttributeType": "S"} for key in ("PK", "SK")
            ],
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
        )
        yield (
            DynamoManagementAdmission("api-main", lambda: now[0]),
            DynamoManagementAdmission("api-main", lambda: now[0]),
            now,
        )


def test_same_owner_cannot_occupy_two_invocations_even_across_api_instances(gates):
    first, second, _ = gates
    with first.hold("alice"):
        with pytest.raises(ManagementBusy), second.hold("alice"):
            pytest.fail("Concurrent admission")
        with second.hold("bob"):
            pass
    with second.hold("alice"):
        pass


def test_uncertain_invocation_keeps_lease_until_lambda_must_have_finished(gates):
    first, second, now = gates
    with pytest.raises(ManagementUnavailable), first.hold("alice"):
        raise ManagementUnavailable(uncertain=True)
    with pytest.raises(ManagementBusy), second.hold("alice"):
        pass
    now[0] += 61
    with second.hold("alice"):
        pass


def test_completed_http_error_releases_lease_and_burst_refills(gates):
    first, second, now = gates
    with pytest.raises(ValueError), first.hold("alice"):
        raise ValueError("completed 404")
    for _ in range(7):
        with second.hold("alice"):
            pass
    with pytest.raises(ManagementBusy), second.hold("alice"):
        pass
    now[0] += 2
    with second.hold("alice"):
        pass


def test_lambda_throttle_is_a_service_unavailable_contract():
    def invoke(**_):
        raise ClientError({"Error": {"Code": "TooManyRequestsException"}}, "Invoke")

    service = McpManagement("management", SimpleNamespace(invoke=invoke))
    with pytest.raises(ManagementUnavailable):
        service.listed(
            "alice", AuditContext(actor_type="user", actor_id="alice", request_id="test")
        )


def test_failed_release_does_not_turn_completed_revocation_into_an_error(
    gates, monkeypatch, caplog
):
    first, second, now = gates
    if not isinstance(first, DynamoManagementAdmission):
        return

    def unavailable(**_):
        raise ClientError(
            {"Error": {"Code": "ProvisionedThroughputExceededException"}}, "UpdateItem"
        )

    monkeypatch.setattr(first.table, "update_item", unavailable)
    completed = []
    with first.hold("alice"):
        completed.append("revoked")
    assert completed == ["revoked"]
    assert "mcp.management_lease_release_failed" in caplog.text
    with pytest.raises(ManagementBusy), second.hold("alice"):
        pass
    now[0] += 61
    with second.hold("alice"):
        pass
