"""A project-bound MCP client for a UI or an agent. No model, SQL or intake lives here."""

import json
import re
from typing import Any

from mcp.client import Client
from mcp.shared.exceptions import MCPError
from mcp.types import TextResourceContents

from application.observing import Watch, polling_watch
from application.questions.question_intake import ClarificationReply, QuestionInput
from mcp_contract.data import DataKind, Incomplete, data_uri, joined

STATUS = re.compile(r"Knoria (\d{3}): (.*)", re.DOTALL)


class McpCallError(Exception):
    """A safe service error, retaining API status across the MCP tool-error boundary."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status, self.detail = status, detail


def refused(text: str) -> McpCallError:
    match = STATUS.search(text)
    if match is None:
        return McpCallError(502, "MCP 요청을 처리하지 못했습니다.")
    return McpCallError(int(match[1]), match[2][:800])


class ProjectClient:
    def __init__(self, client: Client, project_id: str, watch: Watch = polling_watch) -> None:
        self._client, self.project_id = client, project_id
        # A host capability, never an MCP tool offered to a model or a remote caller.
        self.watch = watch

    async def tool_schemas(self) -> list[dict[str, Any]]:
        listed = await self._client.list_tools()
        return [
            {
                "name": tool.name,
                "description": tool.description or "",
                "inputSchema": tool.input_schema,
            }
            for tool in listed.tools
        ]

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
            raise refused(" ".join(getattr(item, "text", "") for item in result.content))
        if not isinstance(result.structured_content, dict):
            raise McpCallError(502, "MCP 응답 형식이 올바르지 않습니다.")
        return result.structured_content

    async def page(self, uri: str) -> dict[str, Any]:
        """One page of a data resource: the UI's complete data is read as resources."""
        try:
            result = await self._client.read_resource(uri)
        except MCPError as error:
            # A refusal (403, 404, 409, 429) arrives as the resource's error message.
            raise refused(error.error.message) from error
        try:
            [content] = result.contents
            if not isinstance(content, TextResourceContents):
                raise ValueError("content")
            found = json.loads(content.text)
        except ValueError as error:
            raise McpCallError(502, "MCP 응답 형식이 올바르지 않습니다.") from error
        if not isinstance(found, dict):
            raise McpCallError(502, "MCP 응답 형식이 올바르지 않습니다.")
        return found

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
        async def fetch(offset: int, revision: str) -> dict[str, Any]:
            uri = data_uri(
                self.project_id, kind, object_id, version=version, offset=offset, revision=revision
            )
            return await self.page(uri)

        try:
            value, _ = await joined(kind, fetch)
        except Incomplete as error:
            raise McpCallError(502, "MCP 원본 데이터가 온전하지 않습니다.") from error
        return value

    # Every field of intake's model is passed: the tools take exactly those (server.intake).
    async def ask(self, body: QuestionInput) -> dict[str, Any]:
        result = await self.call("ask", **body.model_dump(mode="json"))
        return await self.data("question", result["question_id"])

    async def reply(self, question_id: str, body: ClarificationReply) -> dict[str, Any]:
        result = await self.call("reply", question_id=question_id, **body.model_dump(mode="json"))
        return await self.data("question", result["question_id"])

    async def cancel(self, question_id: str) -> dict[str, Any]:
        result = await self.call("cancel_question", question_id=question_id)
        return await self.data("question", result["question_id"])
