"""Bounded calls to Knoria. Tool arguments never supply a URL or an authentication header."""

import json
import re
from typing import Any, Protocol
from urllib.parse import quote

import httpx
from mcp.server.mcpserver.exceptions import ToolError

MAX_API_BYTES = 16 * 1024**2
# A whole value read a page at a time (mcp_contract.data): each page is one response.
MAX_DATA_BYTES = 64 * 1024**2
MAX_TOOL_BYTES = 96_000
_GET = re.compile(
    r"^/projects(?:/[^/]+/(?:knowledge/(?:versions|pages|source-context"
    r"|project-graph(?:/documents/[^/]+|/data)?|decisions/definitions)"
    r"|documents(?:/search/meaning|/[^/]+(?:/(?:segments|analysis))?)?"
    r"|document-collections(?:/imports/[^/]+(?:/records)?)?"
    r"|conversations(?:/[^/]+/questions)?|question-options"
    r"|questions/[^/]+(?:/progress)?))?$"
)
_POST = re.compile(r"^/projects/[^/]+/questions(?:/[^/]+/(?:reply|cancel))?$")


class ApiError(ToolError):
    def __init__(self, status: int, message: str) -> None:
        self.status = status
        super().__init__(f"Knoria {status}: {message}")


class Api(Protocol):
    async def get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]: ...
    async def post(self, path: str, body: dict[str, Any]) -> dict[str, Any]: ...


def segment(value: str) -> str:
    """Keep IDs in one URL segment, including when supplied by an untrusted model."""
    if (
        not value.strip()
        or len(value) > 240
        or value in {".", ".."}
        or any(ord(char) < 32 or char in "/\\%?#" for char in value)
    ):
        raise ToolError("Use a non-empty ID returned by a Knoria tool.")
    return quote(value, safe="")


def project_path(project_id: str) -> str:
    return f"/projects/{segment(project_id)}"


def bounded(body: dict[str, Any], *, budget: int = MAX_TOOL_BYTES) -> dict[str, Any]:
    if len(json.dumps(body, ensure_ascii=False).encode()) > budget:
        raise ToolError(
            "This result exceeds the tool's response budget. Use a smaller limit or a specific ID."
        )
    return body


class KnoriaApi:
    """A client configured by the operator (stdio) or backed by the private ASGI API."""

    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client

    async def get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        return await self._request("GET", path, params=params)

    async def post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        # A lost POST is never retried here: it may already have started a data query.
        return await self._request("POST", path, body=body)

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not (_GET.fullmatch(path) if method == "GET" else _POST.fullmatch(path)):
            raise ToolError("This API path is not available to MCP.")
        try:
            async with self._client.stream(method, path, params=params, json=body) as response:
                data = bytearray()
                async for chunk in response.aiter_bytes():
                    data.extend(chunk)
                    if len(data) > MAX_API_BYTES:
                        raise ToolError(
                            "The API response is too large. Narrow the requested scope."
                        )
                if response.status_code >= 500:
                    raise ApiError(
                        response.status_code, "The service could not complete this request."
                    )
                try:
                    found = json.loads(data)
                except (ValueError, UnicodeDecodeError) as error:
                    raise ToolError("Knoria returned an invalid response.") from error
                if response.is_error:
                    detail = (
                        found.get("detail", "Request refused")
                        if isinstance(found, dict)
                        else "Request refused"
                    )
                    raise ApiError(response.status_code, str(detail)[:800])
                if not isinstance(found, dict):
                    raise ToolError("Knoria returned an unexpected response shape.")
                return found
        except httpx.HTTPError as error:
            raise ToolError(
                "Knoria could not be reached. A submitted question may still be running; "
                "check its ID before submitting it again."
            ) from error
