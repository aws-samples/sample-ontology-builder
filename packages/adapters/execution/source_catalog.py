"""A source's catalog reached in the worker Lambda, whose role customer accounts trust:
both sides of the call (application.projects.source_catalog)."""

from typing import Any

from adapters.execution import lambdas
from application.projects.source_catalog import AthenaGlueConnector
from core.sources.athena_glue import AthenaGlueAccess, AthenaGlueConfig, SourceUnreachable
from core.sources.catalog import Catalog


class WorkerAthenaGlueConnector:
    """The same, run in the worker: the API's own role cannot reach customer accounts."""

    def __init__(self, function_name: str) -> None:
        self._name = function_name

    def _call(self, op: str, project_id: str, config: AthenaGlueAccess) -> Any:
        body = lambdas.call(
            self._name,
            {
                "action": "athena_glue",
                "op": op,
                "project_id": project_id,
                "config": config.model_dump(mode="json"),
            },
        )
        if "unreachable" in body:
            raise SourceUnreachable(body["unreachable"])
        return body["result"]

    def list_databases(self, access: AthenaGlueAccess, project_id: str) -> list[str]:
        return self._call("list_databases", project_id, access)

    def capture(self, config: AthenaGlueConfig, project_id: str) -> Catalog:
        return Catalog.model_validate(self._call("capture", project_id, config))


def connect(connector: AthenaGlueConnector, event: dict[str, Any]) -> dict[str, Any]:
    """The worker's side of WorkerAthenaGlueConnector."""
    try:
        if event["op"] == "list_databases":
            access = AthenaGlueAccess.model_validate(event["config"])
            return {"result": connector.list_databases(access, event["project_id"])}
        config = AthenaGlueConfig.model_validate(event["config"])
        return {"result": connector.capture(config, event["project_id"]).model_dump(mode="json")}
    except SourceUnreachable as error:
        return {"unreachable": str(error)}
