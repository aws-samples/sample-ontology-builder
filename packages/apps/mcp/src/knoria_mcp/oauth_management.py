"""Private IAM-authenticated Lambda commands. No command can create or widen a grant."""

import time
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from adapters.persistence.mcp_oauth import DynamoOAuthState
from application.mcp_oauth.connections import AuditContext, Connections
from application.settings import get_settings


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    kind: Literal["mcp_connection_management"]
    action: Literal["list", "previous", "revoke", "revoke_all"]
    owner: str = Field(min_length=1, max_length=240)
    request_id: str = Field(min_length=1, max_length=128)
    connection_id: str | None = Field(default=None, min_length=1, max_length=128)

    @model_validator(mode="after")
    def identifier(self) -> Command:
        if (self.action == "revoke") != (self.connection_id is not None):
            raise ValueError("Only individual revocation takes a connection identifier.")
        return self


def execute(event: dict[str, Any], service: Connections | None = None) -> dict[str, Any]:
    command = Command.model_validate(event)
    service = service or Connections(
        DynamoOAuthState(get_settings().mcp_auth_table_name), lambda: int(time.time())
    )
    audit = AuditContext(actor_type="user", actor_id=command.owner, request_id=command.request_id)
    if command.action == "list":
        result: Any = [v.model_dump(mode="json") for v in service.listed(command.owner, audit)]
    elif command.action == "previous":
        result = [v.model_dump(mode="json") for v in service.previous(command.owner)]
    elif command.action == "revoke":
        result = service.revoke(command.owner, command.connection_id or "", audit)
    else:
        service.revoke_all(command.owner, audit)
        result = None
    return {"result": result}


def handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    try:
        Command.model_validate(event)
    except ValidationError:
        return {"error": "invalid_management_command"}
    return execute(event)
