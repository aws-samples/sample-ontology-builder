"""Does offering the agent get_related_knowledge make its turns worse? The same questions
are asked of the actual agent on the synthetic comparison world, with the tool offered and
without it (the base: mcp_contract.agent.ALLOWED without it), several runs each.

    env -u AWS_BEARER_TOKEN_BEDROCK mise exec -- \
        uv run python scripts/agent_related_ab.py --live --runs 2 \
        --out docs/local/agent-chat/related-ab.json

The world is agent_compare_fixture's, with a second analysed document defining 매출
otherwise than the policy, and the project graph refreshed over both. Claude is called on
the operator's Bedrock account; nothing operational is read or written. Counted per arm
and case: completed, failed, tool calls, whether get_related_knowledge was called, whether
the answer names the other document and the different definition (relationship cases),
the expected figure (data cases), elapsed time and model cost.
"""

import argparse
import asyncio
import json
import logging
import statistics
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import mcp_contract.agent as agent_tools
from agent_compare_fixture import PROJECT, USER, World
from botocore.config import Config

from adapters.models.agent_streaming import StreamingClaudeAgentModel
from adapters.models.bedrock import model_client
from application.documents.document_store import load_segment, save_analysis, save_segment
from application.questions.agent_models import TurnInput
from application.questions.question_models import claude_only
from core.documents.model import Document, DocumentAnalysis, DocumentStatement, Evidence, Segment
from knoria_answerer.agent_stream import AgentServices, stream
from knoria_answerer.stream import Services

GUIDE = "매출은 결제 상태와 관계없이 모든 거래 금액의 합계로 집계합니다."
POLICY_SAID = "매출은 결제 완료(paid) 거래 금액의 합계이며 환불(refunded) 거래는 제외합니다."
# (case, question, what a good answer holds: every one of the words, any of each group)
CASES: list[tuple[str, str, list[list[str]]]] = [
    ("related_conflict", "매출을 운영 정책과 다르게 정의한 문서가 있어?", [["집계 가이드"]]),
    ("related_document", "운영 정책 문서는 어떤 문서와 이어져 있어?", [["집계 가이드"]]),
    ("exact", "매출 정의가 뭐야?", [["paid", "결제 완료"]]),
    ("document", "문서에서 정한 환불 요청 가능 기간은 며칠이야?", [["7일"]]),
    ("data", "2026년 7월 1일부터 3일까지 매출 합계를 알려줘", [["600"]]),
    (
        "mixed",
        "문서의 매출 정의를 확인하고 2026년 7월 1일부터 3일까지 매출도 계산해줘",
        [["600"], ["paid", "결제 완료"]],
    ),
]


def analysed(world: World) -> None:
    """The policy's definition read as an analysis, a guide defining it otherwise, and the
    project graph over both, as a refresh after publication leaves them."""
    state = world.app.state
    now = datetime.now(UTC)
    policy = state.documents.get(PROJECT, "policy")
    text = load_segment(state.document_files, PROJECT, "policy", 0).text
    guide = Document(
        id="guide", project_id=PROJECT, name="집계 가이드.txt", media_type="text/plain",
        uploaded_by=USER, uploaded_at=now, status="analyzed", segments=1, analysis_version=1,
        summary="매출 집계 기준을 설명하는 가이드",
    )  # fmt: skip
    state.documents.put(guide)
    save_segment(
        state.document_files, PROJECT, "guide", Segment(index=0, kind="page", page=1, text=GUIDE)
    )
    for document, said, page in ((policy, POLICY_SAID, text), (guide, GUIDE, GUIDE)):
        start = page.index(said)
        state.documents.put(document.model_copy(update={"analysis_version": 1}))
        save_analysis(
            state.document_files,
            DocumentAnalysis(
                project_id=PROJECT, document_id=document.id, version=1,
                created_at=now, model="fixture", prompt_version="fixture",
                statements=[
                    DocumentStatement(
                        id="s1", kind="definition", term="매출", text=said,
                        evidence=Evidence(
                            segment=0, start=start, end=start + len(said), quote=said
                        ),
                    )
                ],
            ),
        )  # fmt: skip
    offset, batch = 0, ""
    while offset is not None:
        done = state.project_graph.refresh(PROJECT, offset=offset, limit=8, batch=batch)
        offset, batch = done["next"], done["batch"]


async def ask(world: World, model_id: str, client: Any, index: int, text: str) -> dict[str, Any]:
    service = world.app.state.agent_service
    turn = service.create(
        PROJECT,
        USER,
        TurnInput(question=text, request_id=f"related-ab-{index:05d}", model_id=model_id),
    )
    services = AgentServices(
        Services(api=world.app, poll_seconds=0.1), StreamingClaudeAgentModel((model_id,), client)
    )
    began = time.monotonic()
    async for _ in stream(services, USER, PROJECT, turn.id):
        pass
    turn = service.get(PROJECT, turn.id, USER)
    results = {
        block["toolResult"]["toolUseId"]: block["toolResult"]["content"][0]["text"][:1500]
        for message in turn.messages
        if message["role"] == "user"
        for block in message["content"]
        if "toolResult" in block
    }
    return {
        "results": [results.get(c.id, "") for c in turn.calls],
        "status": turn.status,
        "error": turn.error,
        "elapsed_ms": round((time.monotonic() - began) * 1000),
        "calls": [c.name for c in turn.calls],
        "text": turn.text,
        "model_usd": turn.model_usd,
    }


def held(text: str, expected: list[list[str]]) -> bool:
    return all(any(word in text for word in group) for group in expected)


async def run(model_id: str, client: Any, runs: int) -> dict[str, Any]:
    allowed = agent_tools.ALLOWED
    arms = {
        "base": allowed - {"get_related_knowledge"},
        "candidate": allowed | {"get_related_knowledge"},
    }
    found: dict[str, dict[str, list[dict[str, Any]]]] = {arm: {} for arm in arms}
    index = 0
    for run_no in range(runs):
        for arm, tools in arms.items():
            agent_tools.ALLOWED = frozenset(tools)
            for case, text, expected in CASES:
                world = World(client, model_id)
                try:
                    analysed(world)
                    index += 1
                    turn = await ask(world, model_id, client, index, text)
                    turn["held"] = held(turn["text"], expected)
                    found[arm].setdefault(case, []).append(turn)
                    print(
                        f"run {run_no} {arm:9} {case:17} {turn['status']:9} held={turn['held']}"
                        f" calls={turn['calls']}",
                        flush=True,
                    )
                finally:
                    world.close()
    agent_tools.ALLOWED = allowed
    summary = {
        arm: {
            case: {
                "completed": sum(t["status"] == "completed" for t in turns),
                "held": sum(t["held"] for t in turns),
                "related_called": sum("get_related_knowledge" in t["calls"] for t in turns),
                "tool_calls": statistics.mean(len(t["calls"]) for t in turns),
                "elapsed_ms": statistics.median(t["elapsed_ms"] for t in turns),
                "usd": sum(t["model_usd"] or 0 for t in turns),
            }
            for case, turns in cases.items()
        }
        for arm, cases in found.items()
    }
    return {
        "model_id": model_id,
        "created_at": datetime.now(UTC).isoformat(),
        "runs": runs,
        "data": "synthetic, in-memory; no operational reads/writes",
        "summary": summary,
        "turns": found,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", required=True)
    parser.add_argument("--model", default="global.anthropic.claude-sonnet-5-5")
    parser.add_argument("--runs", type=int, default=2)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    claude_only((args.model,))
    logging.basicConfig(level=logging.WARNING)
    client = model_client(
        Config(connect_timeout=5, read_timeout=120, retries={"total_max_attempts": 1})
    )
    report = asyncio.run(run(args.model, client, args.runs))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
