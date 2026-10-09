"""Knoria's knowledge as MCP tools, for agents that answer from a customer's data.

Every tool calls the Knoria API as the person whose token it holds, so what they may
do and see (their role, their data scope, the SQL firewall) is what the agent gets.
The agent never writes SQL: a question goes through the knowledge to a QuerySpec, and
the compiled SQL comes back beside the rows, with what the answer assumed.

    KNORIA_API_URL=https://<knoria>/api KNORIA_TOKEN=<id token> knoria-mcp
"""

import logging
import os
import time
from typing import Any

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

# How long `ask` waits for an answer before handing back the question to look up later.
ANSWER_WAIT_S = 120.0
POLL_S = 1.5
MAX_ROWS = 200

INSTRUCTIONS = """\
Knoria answers questions about a project's data from its knowledge: the tables, their
measured joins and code dictionaries, business concepts, checked metrics and the terms
its people taught. Start with list_metrics or describe_knowledge to see what a project
knows; then ask in plain words. Do not write SQL: ask, and read the SQL Knoria compiled.
When Knoria asks back (needs_clarification), show the options to the person and pass
their choice to reply."""


class KnoriaApi:
    def __init__(self, client: httpx.Client) -> None:
        self._client = client

    def get(self, path: str) -> Any:
        return self._check(self._client.get(path))

    def post(self, path: str, body: dict[str, Any]) -> Any:
        return self._check(self._client.post(path, json=body))

    @staticmethod
    def _check(response: httpx.Response) -> Any:
        if response.is_error:
            try:
                detail = response.json().get("detail", response.text)
            except ValueError:
                detail = response.text
            # A ToolError reaches the agent with its message; anything else is hidden.
            raise ToolError(f"Knoria {response.status_code}: {detail}")
        return response.json()


def _metric(metric: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": metric["id"],
        "label": metric["label"],
        "description": metric["description"],
        "synonyms": metric["synonyms"],
        "table": metric["table"],
        "computes": metric["aggregation"]
        + (f"({metric['target_column']})" if metric["target_column"] else "(*)")
        + (f" / {metric['divide_by']}" if metric.get("divide_by") else ""),
    }


def _answer(question: dict[str, Any]) -> dict[str, Any]:
    """What an agent needs of an answered question, and nothing of how it is stored."""
    answer = question.get("answer") or {}
    found: dict[str, Any] = {
        "question_id": question["id"],
        "status": question["status"],
        "message": answer.get("message") or question.get("error", ""),
    }
    if question.get("withheld"):
        # Its answer read data its asker's scope no longer covers: the question alone,
        # and why (application.questions.answer_scope).
        found["withheld"] = question["withheld"]
    if answer:
        rows = answer.get("rows", [])
        found |= {
            "columns": answer.get("columns", []),
            "rows": rows[:MAX_ROWS],
            "truncated": len(rows) > MAX_ROWS,
            "sql": answer.get("sql", ""),
            "notes": answer.get("notes", []),
            "knowledge_version": answer.get("knowledge_version"),
        }
        clarification = answer.get("clarification")
        if clarification:
            found["clarification"] = {
                "term": clarification["term"],
                "question": clarification["question"],
                "options": [
                    {"option": i, "label": o["label"], "meaning": o.get("meaning", "")}
                    for i, o in enumerate(clarification.get("options", []))
                ],
            }
    return found


def build_server(api: KnoriaApi, *, wait_s: float = ANSWER_WAIT_S) -> MCPServer:
    server = MCPServer("knoria", instructions=INSTRUCTIONS)

    def wait(project_id: str, question: dict[str, Any]) -> dict[str, Any]:
        deadline = time.monotonic() + wait_s
        while question["status"] == "running" and time.monotonic() < deadline:
            time.sleep(POLL_S)
            question = api.get(f"/projects/{project_id}/questions/{question['id']}")
        return _answer(question)

    @server.tool()
    def list_projects() -> list[dict[str, Any]]:
        """The projects this person is a member of, with their role in each."""
        return [
            {"id": p["id"], "name": p["name"], "description": p["description"], "role": p["role"]}
            for p in api.get("/projects")["projects"]
        ]

    @server.tool()
    def list_metrics(project_id: str) -> dict[str, Any]:
        """The checked metrics of a project and the terms its people taught. No SQL runs."""
        snapshot = api.get(f"/projects/{project_id}/knowledge")["snapshot"]
        return {
            "knowledge_version": snapshot["version"],
            "metrics": [_metric(m) for m in snapshot["metrics"] if m["status"] == "valid"],
            "terms": [
                {"term": t["term"], "meaning": t["meaning"], "synonyms": t["synonyms"]}
                for t in snapshot.get("terms", [])
            ],
        }

    @server.tool()
    def describe_knowledge(project_id: str, table: str | None = None) -> dict[str, Any]:
        """A project's business concepts and their relations, and its tables with what
        joins them. With `table` (database.table): that table's columns in full."""
        snapshot = api.get(f"/projects/{project_id}/knowledge")["snapshot"]
        if table:
            found = next((t for t in snapshot["tables"] if t["id"] == table), None)
            if found is None:
                raise ToolError(f"{table} is not in this project's knowledge")
            return {
                "id": found["id"],
                "label": found["label"],
                "description": found["description"],
                "grain": found["grain"],
                "columns": [
                    {
                        "name": c["name"],
                        "type": c["type"],
                        "label": c["label"],
                        "role": c["role"],
                        "values": c.get("values", []),
                    }
                    for c in found["columns"]
                ],
            }
        return {
            "knowledge_version": snapshot["version"],
            "concepts": [
                {"name": c["name"], "label": c["label"], "synonyms": c["synonyms"]}
                for c in snapshot["concepts"]
            ],
            "relations": [
                {"subject": r["subject"], "object": r["object"], "label": r.get("label", "")}
                for r in snapshot.get("concept_relations", [])
            ],
            "tables": [
                {"id": t["id"], "label": t["label"], "role": t["role"], "grain": t["grain"]}
                for t in snapshot["tables"]
            ],
            "joins": [
                {"from": j["child_table"], "to": j["parent_table"], "on": j["pairs"]}
                for j in snapshot["joins"]
            ],
        }

    @server.tool()
    def ask(project_id: str, question: str, conversation_id: str | None = None) -> dict[str, Any]:
        """Answer a question from the data in plain words. Knoria reads it through the
        knowledge, compiles SQL and runs it; the rows come back with that SQL and what
        was assumed. It may ask back instead (status needs_clarification): then reply."""
        body: dict[str, Any] = {"question": question}
        if conversation_id:
            body["conversation_id"] = conversation_id
        return wait(project_id, api.post(f"/projects/{project_id}/questions", body))

    @server.tool()
    def reply(
        project_id: str,
        question_id: str,
        option: int | None = None,
        text: str | None = None,
        remember: bool = False,
    ) -> dict[str, Any]:
        """Answer what Knoria asked back: one of its options by number, or the person's own
        words; the question is answered again with it. The answer serves that question
        alone; with `remember`, only when the person asks for it, an unknown word's
        meaning is also kept as a term of the knowledge, for review."""
        if (option is None) == (text is None):
            raise ToolError("give either option or text")
        body: dict[str, Any] = {"option": option} if option is not None else {"text": text}
        body["remember"] = remember
        asked = api.post(f"/projects/{project_id}/questions/{question_id}/reply", body)
        return wait(project_id, asked)

    return server


def main() -> None:
    url = os.environ.get("KNORIA_API_URL", "http://localhost:8400").rstrip("/")
    token = os.environ["KNORIA_TOKEN"]
    # stderr is the client's log: one line per poll of an answer is noise there.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    client = httpx.Client(base_url=url, headers={"authorization": f"Bearer {token}"}, timeout=30.0)
    build_server(KnoriaApi(client)).run("stdio")


if __name__ == "__main__":
    main()
