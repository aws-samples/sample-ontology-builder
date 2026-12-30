"""Split polling stays fresh and ordered while overlapping only bounded reads."""

import asyncio
from collections import Counter
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest
from mcp_contract.agent import ModelTools
from mcp_contract.client import McpCallError

from application.questions.agent_models import AgentTurn, ToolCall
from application.questions.question_store import AnsweredScope


class Reads:
    def __init__(self, errors=None):
        self.active = 0
        self.peak = 0
        self.reads = []
        self.finished = []
        self.errors = errors or {}
        self.count = Counter()

    async def call(self, name, *, question_id):
        assert name == "get_question"
        self.reads.append(question_id)
        self.count[question_id] += 1
        self.active += 1
        self.peak = max(self.peak, self.active)
        try:
            for _ in range(1 + int(question_id) % 3):
                await asyncio.sleep(0)
            if question_id in self.errors:
                raise self.errors[question_id]
            return {
                "question_id": question_id,
                "status": "answered",
                "read": self.count[question_id],
            }
        finally:
            self.active -= 1
            self.finished.append(question_id)


def no_mutation(*args):
    raise AssertionError("A read sweep must not mutate or bind a call")


def tools(client):
    return ModelTools(client, no_mutation, no_mutation, no_mutation)


def test_read_sweep_is_bounded_deduplicated_and_ordered():
    async def scenario():
        client = Reads()
        selected = ["5", "1", "0", "3", "2", "7", "9", "8", "1", "5"]
        result = await tools(client)._read_questions(selected)
        assert [part["question_id"] for part in result] == selected
        assert client.peak == 4 and client.active == 0
        assert client.reads == list(dict.fromkeys(selected))
        assert len(client.finished) == len(set(selected))

    asyncio.run(scenario())


def test_every_sweep_reads_current_results_again():
    async def scenario():
        client = Reads()
        reader = tools(client)
        first = await reader._read_questions(["0", "1"])
        second = await reader._read_questions(["0", "1"])
        assert [p["read"] for p in first] == [1, 1]
        assert [p["read"] for p in second] == [2, 2]

    asyncio.run(scenario())


def test_all_reads_finish_before_original_ordered_error_is_raised():
    async def scenario():
        denied = McpCallError(403, "access changed")
        unavailable = McpCallError(503, "temporarily unavailable")
        client = Reads({"2": denied, "0": unavailable})
        with pytest.raises(McpCallError) as error:
            await tools(client)._read_questions(["2", "0", "1", "3", "4", "5", "6"])
        assert error.value is denied
        assert client.active == 0 and len(client.finished) == 7

    asyncio.run(scenario())


def test_cancelling_sweep_cleans_up_active_and_queued_reads():
    async def scenario():
        began = asyncio.Event()
        never = asyncio.Event()
        client = Reads()

        async def block(name, *, question_id):
            client.reads.append(question_id)
            client.active += 1
            if client.active == 4:
                began.set()
            try:
                await never.wait()
            finally:
                client.active -= 1

        client.call = block
        running = asyncio.create_task(tools(client)._read_questions([str(i) for i in range(12)]))
        await asyncio.wait_for(began.wait(), 1)
        running.cancel()
        with pytest.raises(asyncio.CancelledError):
            await running
        assert client.active == 0 and len(client.reads) == 4

    asyncio.run(scenario())


def turn_and_call():
    now = datetime.now(UTC)
    turn = AgentTurn(
        id="turn",
        project_id="project",
        user="reader",
        request_id="poll-test-0001",
        conversation_id="conversation",
        question="Selected independent questions",
        model_id="test",
        created_at=now,
        deadline=now + timedelta(minutes=1),
        scope=AnsweredScope(),
        question_ids=["parent"],
    )
    return turn, ToolCall(id="call", name="ask", arguments={}, question_id="parent")


class SplitReads(Reads):
    @asynccontextmanager
    async def watch(self, *args):
        yield self

    async def wait(self, timeout=None):
        raise AssertionError("An unresolved choice must be returned without waiting")

    async def call(self, name, *, question_id):
        if question_id == "parent":
            return {"question_id": "parent", "status": "split", "parts": ["2", "0", "1"]}
        result = await super().call(name, question_id=question_id)
        result["status"] = {"2": "answered", "0": "needs_clarification", "1": "running"}[
            question_id
        ]
        return result


def test_failed_split_sweep_publishes_no_partial_children_or_progress():
    async def scenario():
        denied = McpCallError(403, "access changed")
        client = SplitReads({"0": denied})
        turn, call = turn_and_call()
        original = turn.model_dump()

        async def checked(turn):
            pass

        reader = ModelTools(client, no_mutation, checked, no_mutation)
        with pytest.raises(McpCallError) as error:
            await reader._wait_question(turn, call)
        assert error.value is denied
        assert turn.model_dump() == original
        assert client.active == 0 and len(client.finished) == 3

    asyncio.run(scenario())


def test_split_sweep_keeps_every_child_and_returns_choice_before_running_sibling():
    async def scenario():
        client = SplitReads()
        turn, call = turn_and_call()

        async def checked(turn):
            pass

        reader = ModelTools(client, no_mutation, checked, checked)
        result = await reader._wait_question(turn, call)
        assert turn.question_ids == ["parent", "2", "0", "1"]
        assert [part["question_id"] for part in result["part_results"]] == ["2", "0", "1"]
        assert [part["status"] for part in result["part_results"]] == [
            "answered",
            "needs_clarification",
            "running",
        ]
        assert client.active == 0 and len(client.finished) == 3

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "fatal",
    [
        McpCallError(401, "Sign in again"),
        McpCallError(403, "Scope changed"),
        {"status": "answered", "withheld": "Scope changed"},
        {"status": "cancelled"},
    ],
)
def test_recoverable_child_read_never_masks_a_later_fatal_outcome(fatal):
    class Client:
        async def call(self, name, *, question_id):
            if question_id == "parent":
                return {"status": "split", "parts": ["first", "second"]}
            if question_id == "first":
                raise McpCallError(503, "Temporary child read failure")
            if isinstance(fatal, BaseException):
                raise fatal
            return fatal

    async def scenario():
        result = (
            await tools(Client()).poll_replies(
                [ToolCall(id="reply", name="reply", arguments={}, question_id="parent")]
            )
        )[0]
        if isinstance(fatal, McpCallError):
            assert result["status_code"] == fatal.status
        else:
            assert all(result[key] == value for key, value in fatal.items())
        assert result["question_id"] == "parent" and result["parts"] == ["first", "second"]

    asyncio.run(scenario())


class Steps:
    """A question whose reads give each of `reads` in turn, and the waits between them."""

    def __init__(self, reads):
        self.reads, self.waits = iter(reads), []

    @asynccontextmanager
    async def watch(self, *args):
        yield self

    async def wait(self, timeout=None):
        self.waits.append(timeout)

    async def call(self, name, *, question_id):
        if question_id == "parent":
            self.now = next(self.reads)
            if isinstance(self.now, list):
                return {"status": "split", "parts": [str(i) for i in range(len(self.now))]}
            return {"question_id": "parent", **self.now}
        return {"question_id": question_id, **self.now[int(question_id)]}


def running(step):
    return {"status": "running", "step": step}


DONE = {"status": "answered"}


@pytest.mark.parametrize(
    ("reads", "soon"),
    [
        # Read again sooner only once nothing but last steps is left to wait for.
        ([running("interpret"), running("query"), running("review"), DONE], [0, 0, 1]),
        ([running("review"), running("review"), running("retry"), DONE], [1, 1, 0]),
        ([[running("query"), DONE], [running("review"), DONE], [DONE, DONE]], [0, 1]),
        ([[running("review"), running("query")], [running("review"), DONE], [DONE, DONE]], [0, 1]),
        # One not begun, or of a release that says no step, is waited for as before.
        ([running(""), {"status": "running"}, DONE], [0, 0]),
    ],
)
def test_a_question_at_its_last_step_is_read_again_without_waiting_for_word_of_it(reads, soon):
    async def scenario():
        client = Steps(reads)
        turn, call = turn_and_call()

        async def fine(turn):
            pass

        reader = ModelTools(client, no_mutation, fine, fine, poll_seconds=0.5)
        await reader._wait_question(turn, call)
        assert [wait == 0.5 for wait in client.waits] == [bool(s) for s in soon]
        # Any other wait lasts to the turn's own end, unless told of a change.
        assert all(wait == 0.5 or 50 < wait <= 60 for wait in client.waits)

    asyncio.run(scenario())


def test_the_last_wait_never_passes_the_turns_own_end():
    turn, _ = turn_and_call()
    turn.deadline = datetime.now(UTC) + timedelta(milliseconds=100)
    assert tools(None)._until_read(turn, [running("review")]) <= 0.1
    turn.deadline = datetime.now(UTC) - timedelta(seconds=1)
    assert tools(None)._until_read(turn, [running("query")]) == 0


class Divided(Reads):
    """A split of 0 and 1 whose part 0 is divided into 2 and 3 as the list is read: the list
    read before says 0, the one after says what 0 became."""

    def __init__(self):
        super().__init__()
        self.lists = [["0", "1"], ["2", "3", "1"]]

    async def call(self, name, *, question_id):
        if question_id.startswith("root"):
            self.reads.append(question_id)
            parts = self.lists.pop(0) if len(self.lists) > 1 else self.lists[0]
            return {"question_id": question_id, "status": "split", "parts": parts}
        found = await super().call(name, question_id=question_id)
        return found | ({"status": "split", "parts": ["2", "3"]} if question_id == "0" else {})

    @asynccontextmanager
    async def watch(self, *_):
        class Changes:
            async def wait(self, _):
                raise AssertionError("every part has ended: nothing is waited for")

        yield Changes()


def test_a_part_divided_as_the_list_was_read_is_read_as_what_it_became():
    now = datetime.now(UTC)
    turn = AgentTurn(
        id="turn", project_id="p", user="u", request_id="divided-part-0001",
        conversation_id="c", question="q", model_id="m", created_at=now,
        deadline=now + timedelta(minutes=5), scope=AnsweredScope(), status="running",
    )  # fmt: skip

    async def nothing(*_):
        return None

    async def scenario(client):
        reader = ModelTools(client, no_mutation, nothing, nothing)
        call = ToolCall(id="ask", name="ask", arguments={}, question_id="root")
        return await reader._wait_question(turn, call)

    result = asyncio.run(scenario(Divided()))
    assert [p["question_id"] for p in result["part_results"]] == ["2", "3", "1"]
    assert {p["status"] for p in result["part_results"]} == {"answered"}
    # A part no list replaces is not read for ever.
    stuck = Divided()
    stuck.lists = [["0", "1"]]
    result = asyncio.run(scenario(stuck))
    assert [p["status"] for p in result["part_results"]] == ["split", "answered"]


def test_a_sweep_of_replies_reads_a_divided_part_as_what_it_became():
    client = Divided()
    call = ToolCall(id="user-reply-0", name="reply", arguments={}, question_id="root")
    [result] = asyncio.run(tools(client).poll_replies([call]))
    assert [p["question_id"] for p in result["part_results"]] == ["2", "3", "1"]
    assert client.reads.count("root") == 2
