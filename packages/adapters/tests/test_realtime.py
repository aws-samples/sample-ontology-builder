import json

import boto3
import pytest
from moto import mock_aws

from adapters.persistence.realtime import DynamoRegistry
from adapters.persistence.realtime_access import DynamoAuthority
from adapters.persistence.realtime_events import changed
from adapters.persistence.realtime_notice import DynamoNotice
from application.realtime import Connection, Subscription, Topic, digest, issue_ticket
from application.refusals import Refused


@pytest.fixture
def registry(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName="realtime",
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": n, "AttributeType": "S"} for n in ("PK", "SK")],
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
        )
        yield DynamoRegistry("realtime")


def test_ticket_consumption_is_atomic_and_expiry_does_not_depend_on_ttl_cleanup(registry):
    token, _ = issue_ticket(registry, "alice", 500, now=100)
    assert registry.consume(digest(token), 120).user == "alice"
    assert registry.consume(digest(token), 120) is None
    token, _ = issue_ticket(registry, "alice", 500, now=100)
    assert registry.consume(digest(token), 161) is None


def test_subscription_and_project_index_change_atomically_and_disconnect_removes_both(registry):
    connection = Connection(id="c", user="alice", expires_at=500)
    registry.connect(connection)
    one = Subscription(project_id="one", topics=[Topic(kind="document")], grant="checked")
    two = Subscription(project_id="two", topics=[Topic(kind="question")], grant="checked")
    updated = connection.model_copy(update={"revision": 2, "subscriptions": [one, two]})
    assert registry.replace(updated, 0)
    assert registry.members("one") == [updated]
    assert registry.members("two") == [updated]
    assert not registry.replace(connection, 0)
    newest = updated.model_copy(update={"revision": 3, "subscriptions": [two]})
    assert registry.replace(newest, 2)
    assert registry.members("one") == []
    registry.remove("c")
    assert registry.get("c") is None and registry.members("two") == []
    assert not registry.replace(
        updated, 3
    )  # A subscribe racing after disconnect cannot resurrect it.


@pytest.mark.parametrize(
    "prefix,field,body,kind,user",
    [
        (
            "QUESTION",
            "question",
            {"asked_by": "alice", "answer": {"rows": [["private"]]}},
            "question",
            "alice",
        ),
        ("ANALYSIS", "run", {"source_id": "s", "catalog_key": "secret"}, "analysis", ""),
        ("DOCUMENT", "document", {"text": "private"}, "document", ""),
        (
            "SOURCE_CONTEXT_DRAFT",
            "body",
            {"source_id": "s", "claims": ["private"]},
            "source_context",
            "",
        ),
    ],
)
def test_stream_projects_only_allowlisted_identifiers(prefix, field, body, kind, user):
    event = changed("event", {"PK": "PROJECT#p", "SK": f"{prefix}#id", field: json.dumps(body)})
    assert event.kind == kind and event.user == user
    wire = json.dumps(event.message())
    assert "private" not in wire and "secret" not in wire and "alice" not in wire


def test_internal_records_and_individual_query_hashes_never_fan_out():
    for partition, key in [
        ("PROJECT#p", "RUNLOCK#s"),
        ("PROJECT#p", "ANALYSIS_PROGRESS#r#UNIT#link#query"),
        ("USER#alice", "PROJECT#p"),
        ("PROJECT#p", "AGENTREQUEST#request"),
    ]:
        assert changed("event", {"PK": partition, "SK": key}) is None
    assert (
        changed("event", {"PK": "PROJECT#p", "SK": "ANALYSIS_PROGRESS#r#STEP#link"}).resource_id
        == "r"
    )


def test_projection_publication_notifies_after_its_head_is_committed_without_exposing_content():
    event = changed(
        "event",
        {
            "PK": "PROJECT_GRAPH#project-one#03",
            "SK": "HEAD#unit",
            "overview": "private source quote",
            "document_id": "private-document",
        },
    )
    assert event.kind == "knowledge" and event.project_id == "project-one"
    assert "private" not in json.dumps(event.message())
    assert changed("event", {"PK": "PROJECT_GRAPH#project-one#03", "SK": "JOB#unit"}) is None
    access = changed(
        "event", {"PK": "PROJECT#project-one", "SK": "EXPANSION#DOCUMENT_ACCESS_EPOCH"}
    )
    assert access.kind == "access"


def test_deployed_authority_reads_only_permission_attributes(registry, monkeypatch):
    registry._table.put_item(Item={"PK": "PROJECT#p", "SK": "META", "name": "private name"})
    registry._table.put_item(
        Item={
            "PK": "PROJECT#p",
            "SK": "MEMBER#bob",
            "role": "viewer",
            "scope_tables": ["dw.visible"],
        }
    )
    authority = DynamoAuthority("realtime")
    calls = []
    get = authority._table.get_item

    def read(**kwargs):
        calls.append(kwargs)
        return get(**kwargs)

    monkeypatch.setattr(authority._table, "get_item", read)
    allowed, grant = authority.select("p", "bob", [Topic(kind="question"), Topic(kind="analysis")])
    assert [t.kind for t in allowed] == ["question"] and grant
    assert all(c["ConsistentRead"] and c["ProjectionExpression"] for c in calls)
    assert [c["Key"]["SK"] for c in calls] == [
        "META",
        "MEMBER#bob",
        "EXPANSION#DOCUMENT_ACCESS_EPOCH",
    ]
    assert calls[-1]["ProjectionExpression"] == "revision"
    registry._table.put_item(
        Item={
            "PK": "PROJECT#p",
            "SK": "EXPANSION#DOCUMENT_ACCESS_EPOCH",
            "revision": 1,
            "body": "private grant policy",
        }
    )
    assert authority.select("p", "bob", [Topic(kind="question")])[1] != grant
    assert "name" not in calls[0]["ProjectionExpression"]
    registry._table.put_item(Item={"PK": "PROJECT#p", "SK": "META", "deleting_at": "now"})
    with pytest.raises(Refused):
        authority.grant("p", "bob", [Topic(kind="question")])


def test_external_result_notice_changes_each_time_and_contains_no_result_body(registry):
    notice = DynamoNotice("realtime")
    notice.knowledge("p")
    key = {"PK": "PROJECT#p", "SK": "NOTICE#knowledge"}
    first = registry._table.get_item(Key=key)["Item"]
    notice.knowledge("p")
    latest = registry._table.get_item(Key=key)["Item"]
    assert latest["revision"] != first["revision"]
    assert set(latest) == {"PK", "SK", "revision"}
    assert changed("event", latest).kind == "knowledge"


@pytest.mark.parametrize(
    "prefix", ["SOURCE_CONTEXT_DRAFT", "SOURCE_CONTEXT_HEAD", "SOURCE_CONTEXT_RUN"]
)
def test_source_context_mutable_records_emit_the_same_safe_topic(prefix):
    event = changed(
        "event",
        {
            "PK": "PROJECT#p",
            "SK": f"{prefix}#id",
            "body": '{"source_id":"s","private":"words"}',
        },
    )
    assert (event.kind, event.resource_id, event.related_id) == ("source_context", "id", "s")
    assert "words" not in json.dumps(event.message())


@pytest.fixture
def management(monkeypatch):
    from botocore.stub import Stubber

    from adapters.execution.realtime import Management

    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    sender = Management("https://gateway.example/live")
    with Stubber(sender._client) as stub:
        yield sender, stub


@pytest.mark.parametrize(
    ("code", "status", "raised"),
    [
        ("GoneException", 410, "Gone"),
        ("ForbiddenException", 403, "Unreachable"),
        ("LimitExceededException", 429, "Transient"),
        ("TooManyRequestsException", 429, "Transient"),
        ("InternalServerError", 500, "Transient"),
    ],
)
def test_gateway_answers_are_told_apart_for_the_service(management, code, status, raised):
    import application.realtime as realtime

    sender, stub = management
    for call in ("post_to_connection", "delete_connection"):
        stub.add_client_error(call, service_error_code=code, http_status_code=status)
    with pytest.raises(getattr(realtime, raised)):
        sender.send("c", {"type": "pong"})
    with pytest.raises(getattr(realtime, raised)):
        sender.close("c")


def test_other_gateway_errors_are_raised_as_they_are_and_sends_make_one_try(management):
    from botocore.exceptions import ClientError, EndpointConnectionError

    import application.realtime as realtime

    sender, stub = management
    stub.add_client_error(
        "post_to_connection", service_error_code="BadRequestException", http_status_code=400
    )
    with pytest.raises(ClientError):
        sender.send("c", {"type": "pong"})
    # The bounded retry is the service's: botocore's own is off for these calls.
    assert sender._client.meta.config.retries["total_max_attempts"] == 1

    def unreachable_endpoint(**_):
        raise EndpointConnectionError(endpoint_url="https://gateway.example")

    sender._client.post_to_connection = unreachable_endpoint
    with pytest.raises(realtime.Transient):
        sender.send("c", {"type": "pong"})
