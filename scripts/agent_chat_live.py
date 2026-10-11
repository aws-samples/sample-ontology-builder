"""Ask the first-screen agent real questions on a synthetic project; keep each transcript.

    env -u AWS_BEARER_TOKEN_BEDROCK mise exec -- \
        uv run python scripts/agent_chat_live.py --live --out docs/local/agent-chat/<run>.json

The project is agent_compare_fixture's, with a users table and two active-user metrics
beside revenue, so an abbreviation can match more than one. Claude is called on the
operator's Bedrock account; nothing operational is read or written. Each transcript
holds the turn's tool calls, the model's final words, the conversation's cards, and what
the final words leak (agent_words.leaks).
"""

import argparse
import asyncio
import json
import logging
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agent_compare_fixture import PROJECT, USER, World
from botocore.config import Config

from adapters.models.agent_streaming import StreamingClaudeAgentModel
from adapters.models.bedrock import model_client
from application.questions.agent_models import TurnInput
from application.questions.agent_words import leaks, names_read
from application.questions.question_models import claude_only
from core.analysis.interpret import Filter
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, MetricKnowledge, TableKnowledge
from knoria_answerer.agent_stream import AgentServices, stream
from knoria_answerer.stream import Services

# Each case is one conversation: its questions, asked in turn.
CASES = [
    ("ambiguous", ["AU 정의가 뭐야", "일간 활성 사용자 수를 말한 거야"]),
    ("exact", ["매출 정의가 뭐야?"]),
    ("document", ["문서에서 정한 환불 요청 가능 기간은 며칠이야?"]),
    ("data", ["2026년 7월 1일부터 3일까지 매출 합계를 알려줘"]),
    ("mixed", ["문서의 매출 정의를 확인하고 2026년 7월 1일부터 3일까지 매출도 계산해줘"]),
    ("ambiguous_data", ["2026년 7월 1일부터 3일까지 AU 몇 명이야?"]),
    (
        "service_choice",
        ["어제 표준 AU / 사업 AU 알려줘", "알파 서비스 기준으로 둘 다 알려줘"],
    ),
    ("stale_yesterday", ["알파 서비스의 어제 표준 AU와 사업 AU를 함께 알려줘"]),
    ("latest_data", ["알파 서비스의 데이터가 있는 가장 최근일 표준 AU와 사업 AU를 알려줘"]),
]
USERS = [
    (1, "2026-07-01", "free"),
    (1, "2026-07-02", "free"),
    (2, "2026-07-02", "pro"),
    (3, "2026-07-03", "pro"),
]


def widen(world: World) -> None:
    """Add a users table and two active-user metrics, which both answer to 'AU'."""
    world.db.execute("CREATE TABLE shop.user_events (user_id BIGINT, day VARCHAR, plan VARCHAR)")
    world.db.executemany("INSERT INTO shop.user_events VALUES (?, ?, ?)", USERS)
    world.db.execute(
        'CREATE VIEW shop."user_events$partitions" AS SELECT DISTINCT day FROM shop.user_events'
    )
    state = world.app.state
    snapshot = KnowledgeSnapshot.model_validate_json(
        state.artifacts.get_json("fixture/knowledge.json")
    )
    users = TableKnowledge(
        id="shop.user_events",
        source_id="fixture",
        database="shop",
        name="user_events",
        label="사용자 접속 기록",
        role="event",
        grain="사용자의 하루 접속 1건",
        rows=len(USERS),
        columns=[
            ColumnKnowledge(name="user_id", type="bigint", label="사용자 ID", role="identifier"),
            ColumnKnowledge(name="day", type="string", label="접속일", role="time"),
            ColumnKnowledge(name="plan", type="string", label="요금제", role="dimension"),
        ],
        temporal_partition_keys=["day"],
        latest_partition={"day": "2026-07-03"},
        earliest_partition={"day": "2026-07-01"},
    )
    common: dict[str, Any] = {
        "table": users.id,
        "aggregation": "count_distinct",
        "target_column": "user_id",
        "time_column": "day",
        "time_semantics": "event",
    }
    metrics = [
        MetricKnowledge(
            id="shop.user_events.daily_active_user_count",
            name="daily_active_user_count",
            label="일간 활성 사용자 수",
            description="하루 동안 한 번 이상 접속한 서로 다른 사용자 수.",
            synonyms=["DAU"],
            **common,
        ),
        MetricKnowledge(
            id="shop.user_events.monthly_active_user_count",
            name="monthly_active_user_count",
            label="월간 활성 사용자 수",
            description="한 달 동안 한 번 이상 접속한 서로 다른 사용자 수.",
            synonyms=["MAU"],
            **common,
        ),
    ]
    widened = snapshot.model_copy(
        update={"tables": [*snapshot.tables, users], "metrics": [*snapshot.metrics, *metrics]}
    )
    for service, label in (("alpha", "알파"), ("beta", "베타")):
        table_id = f"shop.{service}_users"
        world.db.execute(f"CREATE TABLE {table_id} AS SELECT * FROM shop.user_events")
        world.db.execute(
            f'CREATE VIEW shop."{service}_users$partitions" AS SELECT DISTINCT day FROM {table_id}'
        )
        service_table = users.model_copy(
            update={
                "id": table_id,
                "name": f"{service}_users",
                "label": f"{label} 서비스 유저",
            }
        )
        service_metrics = [
            MetricKnowledge(
                id=f"{table_id}.{name}",
                name=name,
                label=metric_label,
                synonyms=[alias],
                description=f"{label} 서비스의 {metric_label}. 당일 접속한 고유 유저 수.",
                **{**common, "table": table_id},
                filters=[Filter(column="plan", op="=", value="pro")] if name == "business" else [],
            )
            for name, metric_label, alias in (
                ("standard", "표준 활성 유저 수", "표준 AU"),
                ("business", "사업 활성 유저 수", "사업 AU"),
            )
        ]
        widened.tables.append(service_table)
        widened.metrics.extend(service_metrics)
    state.artifacts.put_json("fixture/knowledge.json", widened.model_dump_json())


def card(question: Any) -> dict[str, Any]:
    answer = question.answer
    return {
        "id": question.id,
        "status": question.status,
        "question": question.question,
        "agent_turn_id": question.agent_turn_id,
        "message": answer.message if answer else "",
        "rows": answer.rows if answer else [],
        "engine": answer.engine if answer else "",
        "period": answer.spec.period.model_dump(mode="json")
        if answer and answer.engine == "queryspec" and answer.spec and answer.spec.period
        else None,
        "partitions_read": [p.model_dump(mode="json") for p in answer.read.periods]
        if answer and answer.read
        else [],
        "notes": [n.model_dump(mode="json") for n in answer.notes] if answer else [],
        "clarification": answer.clarification.model_dump(mode="json")
        if answer and answer.clarification
        else None,
    }


async def ask(
    world: World, model_id: str, client: Any, index: int, text: str, conversation: str | None
) -> dict[str, Any]:
    service = world.app.state.agent_service
    turn = service.create(
        PROJECT,
        USER,
        TurnInput(
            question=text,
            request_id=f"live-transcript-{index:04d}",
            model_id=model_id,
            conversation_id=conversation,
        ),
    )
    services = AgentServices(
        Services(api=world.app, poll_seconds=0.1), StreamingClaudeAgentModel((model_id,), client)
    )
    began = time.monotonic()
    events = []
    first_text_ms = None
    drafts: set[str] = set()
    async for event in stream(services, USER, PROJECT, turn.id):
        events.append(event)
        if event.get("type") == "agent_turn" and (draft := event["turn"].get("draft")):
            if first_text_ms is None:
                first_text_ms = round((time.monotonic() - began) * 1000)
            drafts.add(draft)
    turn = service.get(PROJECT, turn.id, USER)
    tool_results = {
        block["toolResult"]["toolUseId"]: block["toolResult"]["content"][0]["text"]
        for message in turn.messages
        if message["role"] == "user"
        for block in message["content"]
        if "toolResult" in block
    }
    shown = world.app.state.questions.in_conversation(PROJECT, turn.conversation_id)
    return {
        "question": text,
        "conversation_id": turn.conversation_id,
        "status": turn.status,
        "reference_day": str(turn.reference_day),
        "elapsed_ms": round((time.monotonic() - began) * 1000),
        "first_text_ms": first_text_ms,
        "streamed_fragments": len(drafts),
        "error": turn.error,
        "calls": [
            {
                "name": c.name,
                "arguments": c.arguments,
                "status": c.status,
                "result": tool_results.get(c.id, "")[:3000],
            }
            for c in turn.calls
        ],
        "text": turn.text,
        "leaks": leaks(turn.text, names_read(turn.messages)),
        "cards": [card(q) for q in shown],
        "model_calls": turn.model_calls,
        "input_tokens": turn.input_tokens,
        "output_tokens": turn.output_tokens,
        "model_usd": turn.model_usd,
        "errors": [e for e in events if e.get("type") == "error"],
    }


async def run(model_id: str, client: Any, only: set[str]) -> dict[str, Any]:
    transcripts: dict[str, list[dict[str, Any]]] = {}
    for index, (case, texts) in enumerate(CASES):
        if only and case not in only:
            continue
        world = World(client, model_id)
        try:
            widen(world)
            turns: list[dict[str, Any]] = []
            for step, text in enumerate(texts):
                conversation = turns[-1]["conversation_id"] if turns else None
                turns.append(
                    await ask(world, model_id, client, index * 10 + step, text, conversation)
                )
                print(f"{case}[{step}]: {turns[-1]['status']} leaks={turns[-1]['leaks']}")
            transcripts[case] = turns
        finally:
            world.close()
    return {
        "model_id": model_id,
        "created_at": datetime.now(UTC).isoformat(),
        "data": "synthetic, in-memory DuckDB; no operational reads/writes",
        "transcripts": transcripts,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", required=True)
    parser.add_argument("--model", default="global.anthropic.claude-sonnet-5-5")
    parser.add_argument("--only", default="", help="comma-separated case names")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    claude_only((args.model,))
    logging.basicConfig(level=logging.WARNING)
    client = model_client(
        Config(connect_timeout=5, read_timeout=60, retries={"total_max_attempts": 1})
    )
    only = {c for c in args.only.split(",") if c}
    report = asyncio.run(run(args.model, client, only))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
