"""Two ordinary reply jobs may run; their intake and host state changes stay serial."""

from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime
from typing import Any, Protocol, runtime_checkable

from application.observing import ChangeWaiter
from application.questions.agent_models import AgentTurn, ToolCall


@runtime_checkable
class BatchTools(Protocol):
    async def start_reply(self, turn: AgentTurn, call: ToolCall) -> dict[str, Any]: ...
    async def poll_replies(self, calls: list[ToolCall]) -> list[dict[str, Any]]: ...
    def watch_replies(self) -> AbstractAsyncContextManager[ChangeWaiter]: ...


def terminal(result: dict[str, Any]) -> bool:
    return (
        bool(result.get("withheld"))
        or result.get("status_code") in {401, 403}
        or result.get("status") == "cancelled"
    )


def ready(result: dict[str, Any]) -> bool:
    if result.get("tool_error") or result.get("withheld"):
        return True
    if result.get("status") == "running":
        return False
    if result.get("status") != "split":
        return True
    parts = result.get("part_results", [])
    return any(
        p.get("status") == "needs_clarification" and not p.get("withheld") for p in parts
    ) or all(p["status"] != "running" for p in parts)


async def run(
    turn: AgentTurn,
    tools: BatchTools,
    *,
    check: Callable[[AgentTurn], Awaitable[None]],
    checkpoint: Callable[[AgentTurn], Awaitable[None]],
    guard: Callable[[dict[str, Any]], None],
    observe: Callable[[AgentTurn, ToolCall, dict[str, Any]], Awaitable[None]],
    finish: Callable[[AgentTurn, ToolCall, dict[str, Any]], Awaitable[None]],
) -> None:
    """Use at most two admitted ordinary roots, never two mutable bound requests.

    Acceptance is the existing question_ids checkpoint; a lost receipt repeats the
    same pre-recorded ID. Only intake reserves capacity or consumes a person's reply.
    """
    ids = [f"user-reply-{index}" for index in range(len(turn.reply_batch))]

    def calls() -> list[ToolCall]:
        found = {call.id: call for call in turn.calls}
        return [found[id] for id in ids if id in found]

    # A later lane may have failed while an earlier one was still running. Honour
    # every saved terminal result before dispatching anything after a recovery.
    for saved in calls():
        if saved.finished_at is not None:
            guard(saved.result or {})

    async with tools.watch_replies() as changes:
        while True:
            await check(turn)
            live = [
                c for c in calls() if c.finished_at is None and c.question_id in turn.question_ids
            ]
            while len(live) < 2:
                await check(turn)
                call = next(
                    (
                        c
                        for c in calls()
                        if c.finished_at is None and c.question_id not in turn.question_ids
                    ),
                    None,
                )
                if call is None:
                    if len(calls()) == len(ids):
                        break
                    call_id = ids[len(calls())]
                    call = ToolCall(
                        id=call_id,
                        name="reply",
                        arguments={},
                        question_id=turn.question_id_for(call_id),
                    )
                    turn.calls.append(call)
                turn.status = "running"
                call.status, call.started_at = "running", call.started_at or datetime.now(UTC)
                turn.advance("query", call.id)
                await checkpoint(turn)
                result = await tools.start_reply(turn, call)
                await check(turn)
                if terminal(result):
                    await finish(turn, call, result)
                if result.get("status_code") == 429:
                    elapsed = (datetime.now(UTC) - call.started_at).total_seconds()
                    if elapsed >= turn.limits.admission_wait_seconds:
                        await finish(turn, call, result)
                        continue
                    call.status = "waiting"
                    turn.status = "running" if live else "waiting"
                    turn.advance("wait", call.id)
                    await checkpoint(turn)
                    break
                if result.get("tool_error"):
                    await finish(turn, call, result)
                    continue
                if result.get("question_id") != call.question_id:
                    raise ValueError("질문 ID가 턴 기록과 다릅니다.")
                if call.question_id not in turn.question_ids:
                    turn.question_ids.append(call.question_id)
                await checkpoint(turn)
                live.append(call)
            if live:
                results = await tools.poll_replies(live)
                await check(turn)
                if len(results) != len(live):
                    raise ValueError("질문 조회 결과가 턴 기록과 다릅니다.")
                # No success from a partly forbidden sweep is published. Save the
                # fatal outcome first, so a crash still fences the next dispatch.
                for call, result in zip(live, results, strict=True):
                    if terminal(result):
                        await finish(turn, call, result)
                finished = False
                for call, result in zip(live, results, strict=True):
                    await observe(turn, call, result)
                    if ready(result):
                        await finish(turn, call, result)
                        finished = True
                if finished:
                    continue
            if len(calls()) == len(ids) and all(c.finished_at is not None for c in calls()):
                return
            await changes.wait(max(0, (turn.deadline - datetime.now(UTC)).total_seconds()))
