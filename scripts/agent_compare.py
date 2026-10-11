"""Compare the actual chatbot paths against the same references and immutable dataset.

    mise exec -- uv run python scripts/agent_compare.py --live --out docs/local/agent.json

--live sends this synthetic fixture to Claude on the operator's Bedrock account. Nothing
is deployed or written to an operational project. An absent/failed result never passes.
The report records the dataset digest, model, reference revision, checks, full-turn
latency, model tokens, estimated cost and tool/query counts for both paths.
"""

import argparse
import asyncio
import hashlib
import json
import logging
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agent_compare_fixture import PROJECT, USER, World, cases
from botocore.config import Config

from adapters.models.agent_streaming import StreamingClaudeAgentModel
from adapters.models.bedrock import model_client
from application.knowledge.evaluation_checks import check_answer, overall
from application.questions.agent_models import TurnInput
from application.questions.question_models import claude_only
from core.bedrock import tokens_of, usd
from core.query.answer import Answer
from knoria_answerer.agent_stream import AgentServices, stream
from knoria_answerer.stream import Services, ask


class Meter:
    def __init__(self, client: Any) -> None:
        self.client = client
        self.calls = 0
        self.tokens: dict[str, int] = {}
        self.cost: float | None = 0

    def converse(self, **request: Any) -> Any:
        self.calls += 1
        response = self.client.converse(**request)
        self.record(response.get("usage", {}), request["modelId"])
        return response

    def record(self, usage: dict[str, Any], model: str) -> None:
        tokens = tokens_of(usage)
        for key, value in tokens.items():
            self.tokens[key] = self.tokens.get(key, 0) + value
        price = usd(tokens, model)
        self.cost = self.cost + price if self.cost is not None and price is not None else None

    def converse_stream(self, **request: Any) -> Any:
        self.calls += 1
        response = self.client.converse_stream(**request)
        source, meter = response["stream"], self

        class Measured:
            def __iter__(self) -> Any:
                for event in source:
                    if "metadata" in event:
                        meter.record(event["metadata"].get("usage", {}), request["modelId"])
                    yield event

            def close(self) -> None:
                source.close()

        return {**response, "stream": Measured()}


async def evaluate(model_id: str, limit: int, client: Any) -> dict[str, Any]:
    results = []
    source_digest = hashlib.sha256()
    root = Path(__file__).resolve().parents[1]
    for package in (
        "application",
        "mcp_contract",
        "adapters",
        "apps/answerer/src",
        "apps/api/src",
        "core",
    ):
        for source in sorted((root / "packages" / package).rglob("*.py")):
            if "tests" not in source.parts:
                source_digest.update(str(source.relative_to(root)).encode())
                source_digest.update(source.read_bytes())
    data_digest = ""
    for index, case in enumerate(cases()[:limit]):
        sides = {}
        order = ("legacy", "agent") if index % 2 == 0 else ("agent", "legacy")
        for path in order:
            meter = Meter(client)
            world = World(meter, model_id)
            digest = hashlib.sha256(
                json.dumps(world.manifest, sort_keys=True, ensure_ascii=False).encode()
            ).hexdigest()
            if data_digest and digest != data_digest:
                raise ValueError("The paired data or knowledge changed.")
            data_digest = digest
            start = time.monotonic()
            try:
                services = Services(api=world.app, poll_seconds=0.1)
                if path == "agent":
                    service = world.app.state.agent_service
                    turn = service.create(
                        PROJECT,
                        USER,
                        TurnInput(
                            question=case.question,
                            request_id=f"compare-{case.id}-0001",
                            model_id=model_id,
                        ),
                    )
                    events = [
                        e
                        async for e in stream(
                            AgentServices(services, StreamingClaudeAgentModel((model_id,), meter)),
                            USER,
                            PROJECT,
                            turn.id,
                        )
                    ]
                    turn = service.get(PROJECT, turn.id, USER)
                    data = [service.questions.get(PROJECT, id) for id in turn.question_ids]
                    answered = [q.answer for q in data if q and q.answer and q.status == "answered"]
                    if len(answered) == 1:
                        answer = answered[0].model_copy(update={"message": turn.text})
                    elif not answered:
                        answer = Answer(
                            question=case.question,
                            status="chat" if turn.status == "completed" else "failed",
                            message=turn.text or turn.error,
                            knowledge_version=1,
                        )
                    else:
                        # Do not pick whichever result happens to make an assertion pass.
                        answer = Answer(
                            question=case.question,
                            status="not_answerable",
                            knowledge_version=1,
                            message="Multiple results require a reference selecting the result.",
                        )
                    used_tools = [c.name for c in turn.calls]
                else:
                    events = [
                        e
                        async for e in ask(
                            services,
                            USER,
                            {
                                "project_id": PROJECT,
                                "question": case.question,
                                "model_id": model_id,
                            },
                        )
                    ]
                    final = next((e for e in reversed(events) if e["type"] == "answer"), None)
                    answer = (
                        Answer.model_validate(final["answer"])
                        if final and final["answer"]
                        else Answer(
                            question=case.question,
                            status="failed",
                            knowledge_version=1,
                            message="The legacy path did not return an answer.",
                        )
                    )
                    used_tools = ["ask"]
                elapsed = int((time.monotonic() - start) * 1000)
                queries = len(world.sql)
                checks = [
                    check_answer(c, case.question, answer, elapsed, world.query)
                    for c in case.checks
                ]
                # Text answers are a legitimate result for both paths. SQL/data checks
                # still fail when no calculation was returned.
                graded = "answered" if answer.status == "chat" else answer.status
                sides[path] = {
                    "status": answer.status,
                    "verdict": overall(checks, graded),
                    "message": answer.message,
                    "sql": answer.sql,
                    "columns": answer.columns,
                    "rows": answer.rows,
                    "column_types": answer.column_types,
                    "checks": [c.model_dump(mode="json") for c in checks],
                    "latency_ms": elapsed,
                    "model_calls": meter.calls,
                    "tokens": meter.tokens,
                    "estimated_model_usd": meter.cost,
                    "tools": used_tools,
                    "data_queries": queries,
                    "errors": [e for e in events if e["type"] == "error"],
                }
            except Exception as error:
                sides[path] = {
                    "verdict": "unverified",
                    "error": f"{type(error).__name__}: {error}"[:600],
                }
            finally:
                world.close()
        results.append(
            {
                "case_id": case.id,
                "revision": case.revision,
                "question": case.question,
                "order": order,
                "checks": [c.model_dump(mode="json") for c in case.checks],
                **sides,
            }
        )
        print(
            f"{case.id}: legacy={sides['legacy']['verdict']}, agent={sides['agent']['verdict']}",
            flush=True,
        )
    return {
        "mode": "bedrock",
        "model_id": model_id,
        "created_at": datetime.now(UTC).isoformat(),
        "commit": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "working_tree_dirty": bool(
            subprocess.check_output(["git", "status", "--porcelain"], text=True)
        ),
        "source_digest": source_digest.hexdigest(),
        "data": "synthetic, in-memory DuckDB; no operational reads/writes",
        "data_digest": data_digest,
        "knowledge_version": 1,
        "results": results,
        "default_enabled": False,
        "limitations": [
            "Synthetic references do not establish accuracy on customer databases.",
            "Model cost uses the repository's price estimates; actual billing may differ.",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", required=True)
    parser.add_argument("--model", default="global.anthropic.claude-sonnet-5-5")
    parser.add_argument("--limit", type=int, default=5, choices=range(1, 6))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    claude_only((args.model,))
    logging.basicConfig(level=logging.WARNING)
    client = model_client(
        Config(
            connect_timeout=5,
            read_timeout=60,
            retries={"total_max_attempts": 1},
        )
    )
    report = asyncio.run(evaluate(args.model, args.limit, client))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.out.with_suffix(".tmp")
    temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    temporary.replace(args.out)
    return (
        1
        if any(
            side.get("error") or side["verdict"] == "unverified"
            for r in report["results"]
            for side in (r["legacy"], r["agent"])
        )
        else 0
    )


if __name__ == "__main__":
    raise SystemExit(main())
