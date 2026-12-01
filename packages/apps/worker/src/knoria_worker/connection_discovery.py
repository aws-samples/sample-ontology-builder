"""The DBs of this account a person may connect (way B), read with the discovery role: the
API calls this function and shows its list; nothing in the account is changed and no
secret's value is read (adapters.warehouse.connection_discovery)."""

import logging
from typing import Any

from adapters.execution import logs
from adapters.warehouse.connection_discovery import Discovery

logs.configure()
log = logging.getLogger(__name__)


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    found = Discovery().databases()
    log.info("discovery.databases count=%d", len(found))
    return {"databases": [d.model_dump(mode="json") for d in found]}
