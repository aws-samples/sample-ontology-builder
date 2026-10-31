"""A translation of a version is the same knowledge (eval P side finding, 2026-10-23: a
translation chain published a version every ~9 minutes and each aborted the agent turns
running on the one before with 409 "지식 버전이 바뀌었습니다"). Any other version on the
way is changed knowledge."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from application.knowledge.knowledge_store import (
    InMemoryKnowledgeRepository,
    KnowledgeVersion,
    same_knowledge,
)
from application.questions.agent_loop import AgentLoop
from application.questions.agent_models import AgentLimits, AgentTurn
from application.questions.question_store import AnsweredScope
from application.refusals import Refused
from core.query.firewall import EVERYTHING


def version(n: int, origin: str, base: int | None) -> KnowledgeVersion:
    return KnowledgeVersion(
        project_id="p", version=n, created_at=datetime.now(UTC), origin=origin,
        applied="automatic", snapshot_key="s", ontology_key="o", mapping_key="m", tables=0,
        joins=0, metrics=0, valid_metrics=0, base_version=base,
    )  # fmt: skip


def chain(*versions: KnowledgeVersion) -> InMemoryKnowledgeRepository:
    repo = InMemoryKnowledgeRepository()
    replaces = None
    for v in versions:
        repo.put_version(v)
        repo.activate(v, replaces)
        replaces = v.version
    return repo


def test_a_version_reached_by_translations_alone_is_the_same_knowledge():
    repo = chain(
        version(92, "analysis:run-1", None),
        version(93, "translate:en,ja", 92),
        version(94, "translate:en,ja", 93),
    )
    assert same_knowledge(repo, "p", 92) and same_knowledge(repo, "p", 93)
    assert same_knowledge(repo, "p", 94)
    assert not same_knowledge(repo, "p", 91) and not same_knowledge(repo, "p", None)


def test_a_change_on_the_way_is_changed_knowledge():
    repo = chain(
        version(92, "analysis:run-1", None),
        version(93, "term:u", 92),  # a person's term: other definitions
        version(94, "translate:en,ja", 93),
    )
    assert same_knowledge(repo, "p", 93) and not same_knowledge(repo, "p", 92)
    assert same_knowledge(InMemoryKnowledgeRepository(), "p", None)


def turn_on(knowledge_version: int) -> AgentTurn:
    now = datetime.now(UTC)
    return AgentTurn(
        id="t", project_id="p", user="owner", request_id="request-00000001",
        conversation_id="c", question="q", model_id="fake", created_at=now,
        deadline=now + timedelta(minutes=5), scope=AnsweredScope.of(EVERYTHING),
        status="running", limits=AgentLimits(), knowledge_version=knowledge_version,
    )  # fmt: skip


def fully_rescoped(_turn, *, check_evidence=True):
    assert check_evidence, "Without a separate validator the scope check must keep evidence checks"
    return True


def checked(repo: InMemoryKnowledgeRepository, turn: AgentTurn) -> None:
    service = SimpleNamespace(
        get=lambda *_: turn,
        questions=SimpleNamespace(get=lambda *_: None),
        rescoped=fully_rescoped,
        knowledge=repo,
    )
    asyncio.run(AgentLoop(service, None, None).check(turn))  # type: ignore[arg-type]


def test_a_running_turn_goes_on_over_a_translation_and_stops_on_changed_knowledge():
    translated = chain(version(92, "analysis:run-1", None), version(93, "translate:en", 92))
    checked(translated, turn_on(92))  # no 409
    changed = chain(version(92, "analysis:run-1", None), version(93, "analysis:run-2", 92))
    with pytest.raises(Refused) as error:
        checked(changed, turn_on(92))
    assert error.value.status_code == 409


def explored(repo: InMemoryKnowledgeRepository, turn: AgentTurn) -> dict:
    """The graph tool's result for a turn when the project's graph is at version 93."""
    from mcp_contract.agent import ModelTools

    from application.questions.agent_models import ToolCall

    class Client:
        async def call(self, name, **arguments):
            return {"basis": {"knowledge_version": 93, "manifest": "m"}, "nodes": []}

    service = SimpleNamespace(
        get=lambda *_: turn,
        questions=SimpleNamespace(get=lambda *_: None),
        rescoped=fully_rescoped,
        knowledge=repo,
    )
    loop = AgentLoop(service, None, None)  # type: ignore[arg-type]

    async def nothing(*_):
        return None

    async def same(turn, basis):
        return same_knowledge(repo, "p", turn.knowledge_version, basis)

    tools = ModelTools(Client(), lambda _: None, loop.check, nothing, same=same)
    spec = {"toolSpec": {"name": "explore_project_knowledge", "inputSchema": {"json": {}}}}
    tools._specs = {"explore_project_knowledge": spec}
    call = ToolCall(id="g", name="explore_project_knowledge", arguments={})
    return asyncio.run(tools.execute(turn, call))


def test_the_graph_tool_reads_a_translation_of_the_turn_s_knowledge():
    """4dbaad930 review F8: the turn went on over v93 (a translation of v92), but the graph
    tool compared the numbers and refused it."""
    translated = chain(version(92, "analysis:run-1", None), version(93, "translate:en", 92))
    turn = turn_on(92)
    assert explored(translated, turn).get("code") != "knowledge.changed"
    assert turn.graph_manifest == "m"
    changed = chain(version(92, "analysis:run-1", None), version(93, "analysis:run-2", 92))
    with pytest.raises(Refused):
        explored(changed, turn_on(92))


def test_the_graph_is_checked_by_the_version_it_was_read_from():
    """b94768e6c review #8: the graph was read on a changed version (v94) and the active
    version rolled back to a translation (v93) before the check: the read was accepted
    because the active one was the same knowledge, not the one it was read from."""
    v92 = version(92, "analysis:run-1", None)
    v93 = version(93, "translate:en", 92)
    repo = chain(v92, v93)
    repo.put_version(version(94, "change:sum-to-avg", 93))
    reads = {"basis": 94}

    async def same(turn, basis):
        return same_knowledge(repo, "p", turn.knowledge_version, basis)

    from mcp_contract.agent import ModelTools

    from application.questions.agent_models import ToolCall

    class Client:
        async def call(self, name, **arguments):
            basis = {"knowledge_version": reads["basis"], "manifest": "m"}
            return {"basis": basis, "nodes": []}

    async def nothing(*_):
        return None

    spec = {"toolSpec": {"name": "explore_project_knowledge", "inputSchema": {"json": {}}}}
    for basis, refused in ((94, True), (93, False), (92, False)):
        reads["basis"] = basis
        tools = ModelTools(Client(), lambda _: None, nothing, nothing, same=same)
        tools._specs = {"explore_project_knowledge": spec}
        call = ToolCall(id="g", name="explore_project_knowledge", arguments={})
        result = asyncio.run(tools.execute(turn_on(92), call))
        assert (result.get("code") == "knowledge.changed") is refused, basis


def test_an_end_written_is_never_written_over():
    """4dbaad930 review F9: a session-close error after the completed turn was saved
    wrote it failed."""
    from application.knowledge.knowledge_store import InMemoryKnowledgeRepository as Knowledge
    from application.projects.repository import InMemoryProjectRepository, Project
    from application.questions.agent_models import TurnInput
    from application.questions.agent_service import AgentService
    from application.questions.agent_store import InMemoryTurnRepository
    from application.questions.question_store import (
        InMemoryConversationRepository,
        InMemoryQuestionRepository,
    )

    now = datetime.now(UTC)
    projects = InMemoryProjectRepository()
    projects.create(Project("p", "Project", "", now, now), "alice")
    agent = AgentService(
        InMemoryTurnRepository(), projects, Knowledge(), InMemoryConversationRepository(),
        InMemoryQuestionRepository(), ("global.anthropic.claude-sonnet-5-5",),
        relations=lambda _: {},
    )  # fmt: skip
    turn = agent.claim(
        agent.create("p", "alice", TurnInput(request_id="ended-once-00000001", question="q"))
    )
    assert turn is not None
    turn.status, turn.text, turn.finished_at = "completed", "답", datetime.now(UTC)
    agent.save(turn)
    turn.status, turn.error = "failed", "에이전트 연결을 완료하지 못했습니다."
    assert agent.end(turn) is False
    assert agent.turns.get("p", turn.id).status == "completed"
