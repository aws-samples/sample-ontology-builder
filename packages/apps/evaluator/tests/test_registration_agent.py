import asyncio
import json
from datetime import UTC, datetime

import pytest
from strands.models import Model

from application.documents.document_store import InMemoryDocumentFiles
from application.knowledge.evaluation_import_models import ImportSource, SourceRow
from application.knowledge.evaluation_import_service import Registration
from application.knowledge.evaluation_import_store import InMemoryImportRepository
from application.projects.access import Role
from application.projects.repository import InMemoryProjectRepository, Project
from core.untrusted import RULE
from knoria_evaluator.agent import Desk, ProposedDraft, system
from knoria_evaluator.conversation import turn


class Scripted(Model):
    def __init__(self, *replies):
        self.replies = list(replies)
        self.tools = []

    def update_config(self, **config):
        pass

    def get_config(self):
        return {}

    async def structured_output(self, *args, **kwargs):
        raise NotImplementedError
        yield

    async def stream(self, messages, tool_specs=None, system_prompt=None, **kwargs):
        self.tools = tool_specs
        reply = self.replies.pop(0)
        yield {"messageStart": {"role": "assistant"}}
        if isinstance(reply, str):
            yield {"contentBlockStart": {"start": {}}}
            yield {"contentBlockDelta": {"delta": {"text": reply}}}
            yield {"contentBlockStop": {}}
            yield {"messageStop": {"stopReason": "end_turn"}}
        else:
            name, body = reply
            yield {"contentBlockStart": {"start": {"toolUse": {"toolUseId": "t1", "name": name}}}}
            yield {"contentBlockDelta": {"delta": {"toolUse": {"input": json.dumps(body)}}}}
            yield {"contentBlockStop": {}}
            yield {"messageStop": {"stopReason": "tool_use"}}


@pytest.fixture
def services():
    now = datetime.now(UTC)
    projects = InMemoryProjectRepository()
    projects.create(Project("p", "References", "", now, now), "alice")
    projects.add_member("p", "viewer", Role.VIEWER)
    return Registration(InMemoryImportRepository(), None, InMemoryDocumentFiles(), projects)


def test_conversation_prepares_expectations_and_latency_without_a_publish_tool(services):
    session = services.create("p", "alice")
    model = Scripted(
        (
            "propose_cases",
            {
                "cases": [
                    {
                        "reference": {
                            "question": "How many orders?",
                            "checks": [
                                {"kind": "number", "minimum": 12, "maximum": 12},
                                {"kind": "latency", "maximum": 5000},
                            ],
                        }
                    }
                ]
            },
        ),
        "기준 초안 하나를 준비했습니다.",
    )

    async def collect():
        return [
            event
            async for event in turn(
                services,
                "alice",
                {
                    "project_id": "p",
                    "session_id": session.id,
                    "revision": session.revision,
                    "message": "How many orders? Expect 12 and at most 5 seconds.",
                },
                model_id="test",
                region="test",
                model=model,
            )
        ]

    events = asyncio.run(collect())
    assert events[-1]["type"] == "done"
    saved = services.sessions.get("p", session.id)
    assert saved.status == "idle", saved.error
    assert len(saved.drafts) == 1
    assert [c.kind for c in saved.drafts[0].reference.checks] == ["number", "latency"]
    assert not saved.drafts[0].registered_case_id
    assert {t["name"] for t in model.tools} == {
        "read_source",
        "list_drafts",
        "get_draft",
        "propose_cases",
    }
    assert RULE in system()


def test_file_mode_requires_real_rows_and_preserves_wrong_sql_as_an_observation(services):
    session = services.create("p", "alice")
    task = services.begin(session, "thinking")
    source = ImportSource(
        file_id="f",
        name="reference.csv",
        rows=[
            SourceRow(
                location="row 2", text="Sales | How many orders? | X | SELECT 0 FROM shop.orders"
            )
        ],
    )
    desk = Desk(services, session, task, {"f": source}, files_only=True)
    body = {
        "source_file": "f",
        "source_location": "row 2",
        # The row's verdict cell, as the model reads it.
        "observed_verdict": "X",
        "reference": {
            "question": "How many orders?",
            "observed_outcome": "incorrect",
            "observed_sql": "SELECT 0 FROM shop.orders",
            "checks": [{"kind": "sql_result", "value": "SELECT 0 FROM shop.orders"}],
        },
    }
    desk.propose([ProposedDraft.model_validate(body)])
    [draft] = services.sessions.get("p", session.id).drafts
    assert draft.source_quote == source.rows[0].text
    assert draft.reference.source_location == "reference.csv · row 2"
    assert draft.problems()
    with pytest.raises(ValueError):
        desk.propose([ProposedDraft.model_validate({**body, "source_location": "row 99"})])
    with pytest.raises(ValueError):
        desk.propose(
            [
                ProposedDraft.model_validate(
                    {**body, "reference": {**body["reference"], "question": "Invented question?"}}
                )
            ]
        )


def test_viewers_and_other_owners_cannot_invoke_a_registration_turn(services):
    session = services.create("p", "alice")

    async def collect(user):
        return [
            event
            async for event in turn(
                services,
                user,
                {
                    "project_id": "p",
                    "session_id": session.id,
                    "revision": session.revision,
                    "message": "Start",
                },
                model_id="test",
                region="test",
                model=Scripted(),
            )
        ]

    assert asyncio.run(collect("viewer"))[0]["status"] == 403
    assert asyncio.run(collect("outsider"))[0]["status"] == 404
    assert services.sessions.get("p", session.id).status == "idle"


def test_served_agent_caches_its_prompt_and_keeps_its_token_and_call_budget(services, monkeypatch):
    from knoria_evaluator import agent

    configured = {}

    def model(**kwargs):
        configured.update(kwargs)
        return Scripted("ready")

    monkeypatch.setattr(agent, "BedrockModel", model)
    session = services.create("p", "alice")
    task = services.begin(session, "thinking")
    agent.build_agent(
        Desk(services, session, task, {}),
        "global.anthropic.claude-sonnet-5-5",
        "ap-northeast-2",
    )
    assert configured["cache_config"].strategy == "auto"
    assert configured["max_tokens"] == 10000
    assert configured["boto_client_config"].read_timeout == 60
    assert configured["boto_client_config"].retries["total_max_attempts"] == 1


def test_what_a_turn_cost_is_said_by_the_evaluator_s_model(services, monkeypatch):
    """One line of the Knoria metrics a turn (cost_metrics), by Engine evaluator and the
    model it was given: every model call of the turn, however the turn ended."""
    from application.questions import cost_metrics

    said = []
    monkeypatch.setattr(
        cost_metrics,
        "spent",
        lambda tokens, model_id, engine: said.append((engine, model_id, set(tokens))),
    )
    session = services.create("p", "alice")

    async def collect():
        return [
            event
            async for event in turn(
                services,
                "alice",
                {
                    "project_id": "p",
                    "session_id": session.id,
                    "revision": session.revision,
                    "message": "안녕",
                },
                model_id="global.anthropic.claude-sonnet-5-5",
                region="test",
                model=Scripted("네"),
            )
        ]

    asyncio.run(collect())
    tokens = {"input", "cached", "written", "output"}
    assert said == [("evaluator", "global.anthropic.claude-sonnet-5-5", tokens)]


class CutOff(Scripted):
    """A model whose tool call ran past its output tokens, as a large batch did."""

    async def stream(self, messages, tool_specs=None, system_prompt=None, **kwargs):
        yield {"messageStart": {"role": "assistant"}}
        yield {
            "contentBlockStart": {
                "start": {"toolUse": {"toolUseId": "t1", "name": "propose_cases"}}
            }
        }
        yield {"contentBlockDelta": {"delta": {"toolUse": {"input": '{"cases": [{"quest'}}}}
        yield {"contentBlockStop": {}}
        yield {"messageStop": {"stopReason": "max_tokens"}}


def test_a_batch_cut_off_at_the_output_limit_says_so_and_a_batch_is_small(services):
    """A propose_cases call past the model's output tokens fails the turn with what to do
    (continue, in smaller batches), not the generic failure; and a call is held to
    PROPOSE_AT_ONCE drafts, which the prompt and the tool both say."""
    from knoria_evaluator.agent import PROPOSE_AT_ONCE

    session = services.create("p", "alice")

    async def collect():
        return [
            event
            async for event in turn(
                services,
                "alice",
                {
                    "project_id": "p",
                    "session_id": session.id,
                    "revision": session.revision,
                    "message": "초안 작성해 줘",
                },
                model_id="m",
                region="test",
                model=CutOff(),
            )
        ]

    asyncio.run(collect())
    failed = services.sessions.get("p", session.id)
    assert failed.status == "failed"
    assert "너무 길어" in failed.error and "나눠" in failed.error
    assert PROPOSE_AT_ONCE == 8 and "at most 8 per propose_cases call" in system().replace(
        "\n", " "
    )
    held = services.sessions.get("p", session.id)
    task = services.begin(held, "running")
    desk = Desk(services, services.sessions.get("p", session.id), task, {})
    with pytest.raises(ValueError, match="8개 이하"):
        desk._propose([None] * (PROPOSE_AT_ONCE + 1))  # type: ignore[list-item]


def test_a_running_turn_keeps_its_lease_so_a_long_model_call_does_not_lose_its_drafts(services):
    """held() renews the lease of the turn that owns the session once half of it is gone;
    the caller's copy follows the new revision, so the turn's later writes still match."""
    from datetime import timedelta

    from application.knowledge.evaluation_import_service import LEASE

    session = services.create("p", "alice")
    task = services.begin(session, "thinking")
    stored = services.sessions.get("p", session.id)
    stored.lease_until = datetime.now(UTC) + timedelta(seconds=30)
    services.write(stored)
    session.revision, session.lease_until = stored.revision, stored.lease_until

    services.held(session, task)

    renewed = services.sessions.get("p", session.id)
    assert renewed.lease_until > datetime.now(UTC) + LEASE - timedelta(seconds=5)
    assert (session.revision, session.lease_until) == (renewed.revision, renewed.lease_until)
    services.held(session, task)  # the caller's copy still owns it
    assert services.sessions.get("p", session.id).status == "thinking"


def test_a_draft_expecting_a_refusal_requires_the_refusal_status(services):
    from application.knowledge.evaluation_checks import check_answer, overall
    from core.query.answer import Answer

    session = services.create("p", "alice")
    desk = Desk(services, session, services.begin(session, "thinking"), {})
    expected = "다른 상점의 주문은 조회할 수 없습니다."
    body = {
        "expects_refusal": True,
        "reference": {
            "question": "다른 상점의 주문 수는?",
            "checks": [{"kind": "semantic", "value": expected}],
        },
    }
    desk.propose([ProposedDraft.model_validate(body)])
    [draft] = services.sessions.get("p", session.id).drafts
    reference = draft.reference.reference()
    first = reference.checks[0]
    assert (first.kind, first.value, first.required) == ("status", "not_answerable", True)
    # A correct refusal now passes; the same words asked back still fail on their status.
    refused = Answer(
        question=body["reference"]["question"],
        status="not_answerable",
        message=expected,
        knowledge_version=1,
    )
    results = [
        check_answer(c, refused.question, refused, 0, None, lambda *_: (1.0, "같습니다."))
        for c in reference.checks
    ]
    assert overall(results, refused.status) == "passed"
    asked = refused.model_copy(update={"status": "needs_clarification"})
    results = [
        check_answer(c, asked.question, asked, 0, None, lambda *_: (1.0, "같습니다."))
        for c in reference.checks
    ]
    assert overall(results, asked.status) == "failed"
    # A refusal drafted with another expected status is refused, not saved as it is.
    wrong = {
        **body["reference"],
        "checks": [*body["reference"]["checks"], {"kind": "status", "value": "answered"}],
    }
    with pytest.raises(ValueError, match="not_answerable"):
        desk.propose([ProposedDraft.model_validate({**body, "reference": wrong})])
    assert "expects_refusal" in system() and "not_answerable" in system()


def test_observations_the_row_does_not_hold_are_dropped_with_a_question(services):
    session = services.create("p", "alice")
    task = services.begin(session, "thinking")
    source = ImportSource(
        file_id="f",
        name="reference.csv",
        rows=[SourceRow(location="row 2", text="Sales | How many orders? | O")],
    )
    desk = Desk(services, session, task, {"f": source}, files_only=True)
    body = {
        "source_file": "f",
        "source_location": "row 2",
        # A verdict no cell of the row says, and a SQL the row does not hold.
        "observed_verdict": "X",
        "reference": {
            "question": "How many orders?",
            "observed_outcome": "incorrect",
            "observed_sql": "SELECT 1 FROM shop.orders",
        },
    }
    desk.propose([ProposedDraft.model_validate(body)])
    [draft] = services.sessions.get("p", session.id).drafts
    assert (draft.reference.observed_outcome, draft.reference.observed_sql) == ("unknown", "")
    assert any("실행 SQL" in q for q in draft.questions)
    assert any("판정" in q for q in draft.questions)
