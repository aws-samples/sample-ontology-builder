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
    assert realtime_worker.fanout(event, None) == {"batchItemFailures": []}
