import json
from types import SimpleNamespace
from unittest.mock import Mock

from boto3.dynamodb.types import TypeSerializer

from application.realtime import PROTOCOL
from application.refusals import Refused
from knoria_worker import realtime_worker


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
