"""A project-bound MCP client for a UI or an agent. No model, SQL or intake lives here."""

import base64
import binascii
import hashlib
import json
import re
from typing import Any

from mcp.client import Client
from mcp.shared.exceptions import MCPError

from adapters.execution.mcp.api import MAX_API_BYTES
from adapters.execution.mcp.data import DataKind


class McpCallError(Exception):
    """A safe service error, retaining API status across the MCP tool-error boundary."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status, self.detail = status, detail


class ProjectClient:
    def __init__(self, client: Client, project_id: str) -> None:
        self._client, self.project_id = client, project_id

    async def call(self, name: str, **arguments: Any) -> dict[str, Any]:
        # Bound by the authenticated UI request, not an argument supplied by a model.
        arguments["project_id"] = self.project_id
        try:
            result = await self._client.call_tool(name, arguments)
        except MCPError as error:
            raise McpCallError(
                502, "MCP 응답을 받지 못했습니다. 대화 이력을 확인해 주세요."
            ) from error
        if result.is_error:
            text = " ".join(getattr(item, "text", "") for item in result.content)
            match = re.search(r"Knoria (\d{3}): (.*)", text, re.DOTALL)
            status = int(match[1]) if match else 502
            detail = match[2][:800] if match else "MCP 요청을 처리하지 못했습니다."
            raise McpCallError(status, detail)
        if not isinstance(result.structured_content, dict):
            raise McpCallError(502, "MCP 응답 형식이 올바르지 않습니다.")
        return result.structured_content

    async def data(
        self, kind: DataKind, object_id: str = "", *, version: int | None = None
    ) -> dict[str, Any]:
        # Only a read may restart, and only when its snapshot changed. Never retry ask/reply.
        for attempt in range(3):
            try:
                return await self._data(kind, object_id, version)
            except McpCallError as error:
                if error.status != 409 or attempt == 2:
                    raise
        raise AssertionError("unreachable")

    async def _data(self, kind: DataKind, object_id: str, version: int | None) -> dict[str, Any]:
        offset, revision, total = 0, "", 0
        assembled = bytearray()
        while True:
            page = await self.call(
                "read_project_data",
                kind=kind,
                object_id=object_id,
                version=version,
                offset=offset,
                revision=revision,
            )
            try:
                if not revision:
                    revision, total = page["revision"], page["total_bytes"]
                if (
                    not isinstance(total, int)
                    or not 0 < total <= MAX_API_BYTES
                    or page["revision"] != revision
                    or page["total_bytes"] != total
                    or page["offset"] != offset
                    or page["kind"] != kind
                ):
                    raise ValueError("page identity")
                if page["encoding"] == "json":
                    value = page["data"]
                    encoded = json.dumps(
                        value,
                        ensure_ascii=False,
                        separators=(",", ":"),
                        sort_keys=True,
                        allow_nan=False,
                    ).encode()
                    if offset or page["next_offset"] is not None:
                        raise ValueError("inline continuation")
                else:
                    if page["encoding"] != "base64-json":
                        raise ValueError("encoding")
                    chunk = base64.b64decode(page["chunk"], validate=True)
                    if not chunk or len(assembled) + len(chunk) > total:
                        raise ValueError("chunk size")
                    assembled.extend(chunk)
                    if page["next_offset"] is not None:
                        offset = page["next_offset"]
                        if type(offset) is not int or offset != len(assembled) or offset >= total:
                            raise ValueError("continuation")
                        continue
                    encoded = bytes(assembled)
                    value = json.loads(encoded)
                if (
                    len(encoded) != total
                    or hashlib.sha256(encoded).hexdigest() != revision
                    or not isinstance(value, dict)
                ):
                    raise ValueError("integrity")
                return value
            except (KeyError, TypeError, ValueError, binascii.Error) as error:
                raise McpCallError(502, "MCP 원본 데이터가 온전하지 않습니다.") from error

    async def ask(
        self,
        question: str,
        conversation_id: str | None = None,
        model_id: str | None = None,
    ) -> dict[str, Any]:
        result = await self.call(
            "ask", question=question, conversation_id=conversation_id, model_id=model_id
        )
        return await self.data("question", result["question_id"])

    async def reply(self, question_id: str, reply: dict[str, Any]) -> dict[str, Any]:
        result = await self.call("reply", question_id=question_id, **reply)
        return await self.data("question", result["question_id"])

    async def cancel(self, question_id: str) -> dict[str, Any]:
        result = await self.call("cancel_question", question_id=question_id)
        return await self.data("question", result["question_id"])
