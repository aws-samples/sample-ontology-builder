"""WebSocket routes and durable database-change delivery, on their own narrow role."""

import json
import logging
import os
from functools import cache
from typing import Any

from boto3.dynamodb.types import TypeDeserializer
from pydantic import ValidationError

from adapters.execution.realtime import Management
from adapters.persistence.realtime import DynamoRegistry
from adapters.persistence.realtime_access import DynamoAuthority
from adapters.persistence.realtime_events import changed
from application.realtime import MAX_MESSAGE_BYTES, PROTOCOL, Selection, Service
from application.refusals import Refused

log = logging.getLogger(__name__)


@cache
def service() -> Service:
    management = Management(os.environ["KNORIA_REALTIME_MANAGEMENT_URL"])
    return Service(
        DynamoRegistry(os.environ["KNORIA_REALTIME_TABLE_NAME"]),
        DynamoAuthority(os.environ["KNORIA_TABLE_NAME"]),
        management.send,
        management.close,
    )


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    routes = service()
    request = event["requestContext"]
    id, route = request["connectionId"], request["routeKey"]
    try:
        if route == "$connect":
            headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
            routes.connect(id, headers.get("sec-websocket-protocol", ""))
            return {"statusCode": 200, "headers": {"Sec-WebSocket-Protocol": PROTOCOL}}
        if route == "$disconnect":
            routes.registry.remove(id)
            return {"statusCode": 200}
        body = event.get("body", "")
        if not isinstance(body, str) or len(body.encode()) > MAX_MESSAGE_BYTES:
            raise Refused(413, "메시지가 너무 큽니다.")
        message = json.loads(body)
        if not isinstance(message, dict):
            raise Refused(422, "구독 요청을 확인해 주세요.")
        if message.get("action") == "ping":
            routes.heartbeat(id)
        else:
            routes.subscribe(id, Selection.model_validate(message))
        return {"statusCode": 200}
    except ValidationError, ValueError:
        status = 422
    except Refused as error:
        status = error.status_code
    if route != "$connect":
        routes._send(id, {"type": "error", "status": status})
    return {"statusCode": status}


def fanout(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Deliver a batch of the data table's changes. A project whose subscribers could not
    be read is reported from its first record on (a partial batch response): the mapping
    retries from there, a bounded number of times and for minutes at most. Records after it
    are delivered again then, which readers ignore by event ID."""
    records = event.get("Records", [])
    deserializer = TypeDeserializer()
    changes = []
    # Each project's earliest record, as (its number, the identifier as the stream wrote it).
    first: dict[str, tuple[int, str]] = {}
    for record in records:
        stream = record["dynamodb"]
        # NEW_IMAGE: a removal carries only its keys, enough to route all but the private
        # kinds, which then go to no one (their user is in the gone body).
        image = stream.get("NewImage") or stream.get("Keys")
        if image:
            item = {k: deserializer.deserialize(v) for k, v in image.items()}
            change = changed(record["eventID"], item)
            if change is not None:
                changes.append(change)
                sequence = (int(stream["SequenceNumber"]), stream["SequenceNumber"])
                first[change.project_id] = min(first.get(change.project_id, sequence), sequence)
    try:
        failed = service().deliver(changes)
    except Exception:
        # Not one project's subscribers: the service itself. The whole batch again.
        log.exception("realtime.delivery_failed records=%d", len(records))
        failed = set(first)
    if failed:
        log.warning("realtime.delivery_retried projects=%d", len(failed))
        return {"batchItemFailures": [{"itemIdentifier": min(first[p] for p in failed)[1]}]}
    return {"batchItemFailures": []}
