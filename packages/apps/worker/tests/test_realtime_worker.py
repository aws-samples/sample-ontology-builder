import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import boto3
from boto3.dynamodb.types import TypeSerializer
from moto import mock_aws

from adapters.persistence.realtime import DynamoRegistry
from adapters.persistence.realtime_access import DynamoAuthority
from application.realtime import PROTOCOL, Gone, Service, issue_ticket
from application.refusals import Refused
from knoria_worker import realtime_worker

ROLE_FILE = Path(__file__).parents[4] / "docs/operations/iam/narrow-roles.json"
NARROW = json.loads(ROLE_FILE.read_text())


def request(route, body="", **headers):
    return {
        "requestContext": {"connectionId": "connection", "routeKey": route},
        "headers": headers,
        "body": body,
    }


def test_connect_negotiates_the_protocol_only_after_ticket_validation(monkeypatch):
    routes = SimpleNamespace(connect=Mock())
    monkeypatch.setattr(realtime_worker, "service", lambda: routes)
    event = request("$connect", **{"Sec-WebSocket-Protocol": f"{PROTOCOL}, ticket.opaque"})
    assert realtime_worker.handler(event, None) == {
        "statusCode": 200,
        "headers": {"Sec-WebSocket-Protocol": PROTOCOL},
    }
    routes.connect.assert_called_once_with("connection", f"{PROTOCOL}, ticket.opaque")
    routes.connect.side_effect = Refused(401, "expired")
    assert realtime_worker.handler(event, None) == {"statusCode": 401}


def test_invalid_or_oversized_messages_do_not_subscribe(monkeypatch):
    routes = SimpleNamespace(subscribe=Mock(), heartbeat=Mock(), _send=Mock())
    monkeypatch.setattr(realtime_worker, "service", lambda: routes)
    for body in ('{"action":"subscribe","revision":0}', "[]", "{", "x" * 8193):
        assert realtime_worker.handler(request("$default", body), None)["statusCode"] in (413, 422)
    routes.subscribe.assert_not_called()
    realtime_worker.handler(request("$default", '{"action":"ping"}'), None)
    routes.heartbeat.assert_called_once_with("connection")


def test_stream_retry_preserves_the_batch_and_projects_out_private_bodies(monkeypatch):
    serialize = TypeSerializer().serialize
    item = {
        "PK": "PROJECT#p",
        "SK": "QUESTION#q",
        "question": json.dumps({"asked_by": "alice", "answer": {"rows": [["private value"]]}}),
    }
    event = {
        "Records": [
            {
                "eventID": "event",
                "dynamodb": {
                    "NewImage": {k: serialize(v) for k, v in item.items()},
                    "SequenceNumber": "123",
                },
            }
        ]
    }
    deliver = Mock(side_effect=OSError("transient"))
    monkeypatch.setattr(realtime_worker, "service", lambda: SimpleNamespace(deliver=deliver))
    assert realtime_worker.fanout(event, None) == {
        "batchItemFailures": [{"itemIdentifier": "123"}],
    }
    change = deliver.call_args.args[0][0]
    assert change.user == "alice" and "private" not in json.dumps(change.message())
    deliver.side_effect = None
    deliver.return_value = set()
    assert realtime_worker.fanout(event, None) == {"batchItemFailures": []}


def record(id, sequence, image=None, keys=None):
    serialize = TypeSerializer().serialize
    stream = {"SequenceNumber": sequence}
    if image is not None:
        stream["NewImage"] = {k: serialize(v) for k, v in image.items()}
    if keys is not None:
        stream["Keys"] = {k: serialize(v) for k, v in keys.items()}
    return {"eventID": id, "dynamodb": stream}


def test_a_project_that_could_not_be_delivered_is_retried_from_its_first_record(monkeypatch):
    events = {
        "Records": [
            record("a", "100", {"PK": "PROJECT#p1", "SK": "DOCUMENT#d1"}),
            record("b", "200", {"PK": "PROJECT#p2", "SK": "DOCUMENT#d2"}),
            record("c", "300", {"PK": "PROJECT#p1", "SK": "DOCUMENT#d3"}),
            record("d", "400", {"PK": "PROJECT#p2", "SK": "DOCUMENT#d4"}),
        ]
    }
    deliver = Mock(return_value={"p2"})
    monkeypatch.setattr(realtime_worker, "service", lambda: SimpleNamespace(deliver=deliver))
    # From p2's first record on: p1's later record is delivered again, a duplicate by ID.
    assert realtime_worker.fanout(events, None) == {
        "batchItemFailures": [{"itemIdentifier": "200"}]
    }
    deliver.return_value = {"p1", "p2"}
    assert realtime_worker.fanout(events, None) == {
        "batchItemFailures": [{"itemIdentifier": "100"}]
    }


def test_a_removal_has_only_keys_and_a_private_one_goes_to_no_one(monkeypatch):
    events = {
        "Records": [
            record("a", "1", keys={"PK": "PROJECT#p", "SK": "DOCUMENT#d"}),
            record("b", "2", keys={"PK": "PROJECT#p", "SK": "QUESTION#q"}),
            record("c", "3", keys={"PK": "PROJECT#p", "SK": "MEMBER#bob"}),
        ]
    }
    deliver = Mock(return_value=set())
    monkeypatch.setattr(realtime_worker, "service", lambda: SimpleNamespace(deliver=deliver))
    assert realtime_worker.fanout(events, None) == {"batchItemFailures": []}
    document, question, member = deliver.call_args.args[0]
    assert (document.kind, document.resource_id) == ("document", "d")
    # No asker in the keys: the service sends a private kind only to its own user.
    assert (question.kind, question.user) == ("question", "")
    # A member removed still revokes: every subscriber of the project reads its access again.
    assert member.kind == "access"


# A transaction is authorized by the action of each item in it.
ITEM_ACTIONS = {
    "Put": "dynamodb:PutItem",
    "Delete": "dynamodb:DeleteItem",
    "Update": "dynamodb:UpdateItem",
    "ConditionCheck": "dynamodb:ConditionCheckItem",
}


def test_each_entry_point_makes_exactly_the_dynamodb_actions_its_own_role_is_granted(monkeypatch):
    """The routes and delivery have separate roles in docs/operations/iam/narrow-roles.json.
    Every path through the real adapters needs the actions its role is granted, and each of
    them. The routes list no subscribers; delivery registers nothing."""
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    with mock_aws():
        client = boto3.client("dynamodb")
        for name in ("realtime", "data"):
            client.create_table(
                TableName=name,
                BillingMode="PAY_PER_REQUEST",
                AttributeDefinitions=[
                    {"AttributeName": n, "AttributeType": "S"} for n in ("PK", "SK")
                ],
                KeySchema=[
                    {"AttributeName": "PK", "KeyType": "HASH"},
                    {"AttributeName": "SK", "KeyType": "RANGE"},
                ],
            )
        data = boto3.resource("dynamodb").Table("data")
        data.put_item(Item={"PK": "PROJECT#p", "SK": "META"})
        data.put_item(Item={"PK": "PROJECT#p", "SK": "MEMBER#alice", "role": "viewer"})
        registry, authority = DynamoRegistry("realtime"), DynamoAuthority("data")
        made: list[tuple[str, dict]] = []
        recording = {"on": False}

        def recorded(model, params, **_):
            if recording["on"]:
                made.append((model.name, params))

        for table in (registry._table, authority._table):  # each call's own parameters
            table.meta.client.meta.events.register("before-parameter-build.dynamodb", recorded)
        sent: list[tuple[str, dict]] = []
        gone: set[str] = set()

        def send(id, message):
            if id in gone:
                raise Gone()
            sent.append((id, message))

        routes = Service(registry, authority, send, lambda id: None)
        monkeypatch.setattr(realtime_worker, "service", lambda: routes)

        def opened(id):
            on, recording["on"] = recording["on"], False
            token, _ = issue_ticket(registry, "alice", None)  # the API's: neither role's
            recording["on"] = on
            headers = {"Sec-WebSocket-Protocol": f"{PROTOCOL}, {token}"}
            event = {"requestContext": {"connectionId": id, "routeKey": "$connect"}}
            assert realtime_worker.handler({**event, "headers": headers}, None)["statusCode"] == 200

        def route(id, key, body=None):
            event = {"requestContext": {"connectionId": id, "routeKey": key}}
            if body is not None:
                event["body"] = json.dumps(body)
            assert realtime_worker.handler(event, None) == {"statusCode": 200}

        def subscribe(id, revision, *projects):
            topics = [{"kind": "question"}]
            route(
                id,
                "$default",
                {
                    "action": "subscribe",
                    "revision": revision,
                    "subscriptions": [{"project_id": p, "topics": topics} for p in projects],
                },
            )

        def actions():
            found = set()
            for name, params in made:
                if name == "TransactWriteItems":
                    found |= {ITEM_ACTIONS[k] for item in params["TransactItems"] for k in item}
                else:
                    found.add(f"dynamodb:{name}")
            made.clear()
            return found

        def granted(role):
            return {a for a in NARROW[role]["actions"] if a.startswith("dynamodb:")}

        recording["on"] = True
        opened("c1")
        subscribe("c1", 1, "p")  # the project's subscription added
        subscribe("c1", 2)  # and removed
        route("c1", "$default", {"action": "ping"})
        route("c1", "$disconnect")
        assert actions() == granted("realtime_router")
        assert [m["type"] for _, m in sent] == ["subscribed", "subscribed", "pong"]

        recording["on"] = False
        opened("c2")
        subscribe("c2", 1, "p")
        recording["on"] = True
        question = {"PK": "PROJECT#p", "SK": "QUESTION#q", "question": '{"asked_by": "alice"}'}
        changes = {"Records": [record("e1", "1", question)]}
        assert realtime_worker.fanout(changes, None) == {"batchItemFailures": []}
        assert sent[-1] == (
            "c2",
            {
                "type": "changed",
                "id": "e1",
                "project_id": "p",
                "kind": "question",
                "resource_id": "q",
                "related_id": "",
            },
        )
        gone.add("c2")  # its peer has left: delivery removes it
        assert realtime_worker.fanout(changes, None) == {"batchItemFailures": []}
        recording["on"] = False
        assert actions() == granted("realtime_fanout")
        assert registry.get("c2") is None and registry.members("p") == []
