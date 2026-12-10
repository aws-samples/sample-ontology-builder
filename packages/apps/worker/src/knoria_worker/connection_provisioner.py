"""Making and removing a managed JDBC connection (way B), with the provisioner role: the
only code that may create the connector, its roles and the network changes the person
agreed to (adapters.warehouse.connection_provisioner). The API calls it: `secret` at once
(a new DB user's secret, its password in this event only, as CloudFront encrypted it: read
here alone, connection_password), `provision` and `remove` without waiting (minutes: the
screen follows the connection's record)."""

import logging
import os
from typing import Any

from adapters.execution import logs
from adapters.persistence.managed_connections import DynamoManagedConnections
from adapters.warehouse.connection_provisioner import Install, Provisioner
from knoria_worker.connection_password import PasswordKeys, Unreadable

logs.configure()
log = logging.getLogger(__name__)


def install() -> Install:
    env = os.environ
    return Install(
        install=env["KNORIA_INSTALL_ID"],
        region=env["AWS_REGION"],
        account=env["KNORIA_ACCOUNT_ID"],
        worker_role_arn=env["KNORIA_WORKER_ROLE_ARN"],
        boundary_arn=env["KNORIA_CONNECTION_BOUNDARY_ARN"],
        bucket=env["KNORIA_CONNECTION_BUCKET"],
        workgroup=env["KNORIA_CONNECTION_WORKGROUP"],
    )


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    # Its own environment only: the app's settings ask for what it has not (Cognito's).
    connections = DynamoManagedConnections(os.environ["KNORIA_TABLE_NAME"])
    found = connections.get(event["project_id"], event["connection_id"])
    if found is None:
        return {"status": "missing"}
    provisioner = Provisioner(install(), connections)
    op = event["op"]
    if op == "secret":
        try:
            password = PasswordKeys.from_environment().read(event["encrypted_password"])
        except Unreadable as refused:
            # Nothing made: the API removes the record and says why.
            log.warning("connection.secret id=%s refused=%s", found.id, refused.code)
            return {"status": "refused", "code": refused.code}
        done = provisioner.make_secret(found, event["username"], password)
    elif op == "provision":
        done = provisioner.provision(found)
    elif op == "remove":
        done = provisioner.remove(found)
    else:
        raise ValueError(f"unknown op {op!r}")
    log.info("connection.%s id=%s status=%s", op, done.id, done.status)
    return {"status": done.status, "error": done.error}
