"""Document sections arrive before completion, behind the same live access fence."""

import asyncio
import json
from contextlib import aclosing

import pytest

from application.projects.access import Role
from application.questions.agent_loop import ModelReply
from application.questions.agent_models import TurnInput
from core.query.firewall import DataScope
from knoria_answerer.agent_stream import AgentServices, stream
from knoria_answerer.stream import Services
from packages.apps.answerer.tests.test_agent import Model, create, run, tool
from packages.apps.answerer.tests.test_source_answer_continuity import document, project

# Hang guards only: these scenarios finish in well under a second locally, but a shared CI
# runner under the full suite can stall the loop for seconds (a [realtime-revoke] case hit
# an 8 s bound). No assertion depends on these values.
HANG_GUARD = 60
STEP_GUARD = 20


class SectionModel(Model):
    def __init__(
        self, document_id, *, after_first=None, reference=None, cut=False, procedure=False
    ):
        # `procedure`: whether the model, finishing, says the person asks for a procedure
        # (begin_answer's procedure_asked), whose answer is reviewed whole before it shows.
        begin = {"procedure_asked": True} if procedure else {}
        super().__init__(
            tool(
                "get_document_evidence",
                {"document_id": document_id, "segment_index": 0},
                "read-source",
            ),
            tool("begin_answer", begin, "begin-source-answer"),
        )
        self.sections = [
            {"text": "The published price is 10 USD.", "references": [document_id]},
            {
                "text": "This amount comes from the supplied price document.",
                "references": [reference or document_id],
            },
        ]
        self.after_first, self.cut = after_first, cut
        self.composes = 0

    async def stream_compose(
        self, model_id, messages, tools, output_tokens, on_section, *, low_latency=False
    ):
        self.composes += 1
        assert output_tokens >= 4096
        await on_section(self.sections[0])
        if self.after_first:
            await self.after_first()
        await on_section(self.sections[1])
        result = tool("compose_answer", {"sections": self.sections}, "compose-source-answer")
        if self.cut:
            return ModelReply(content=[], stop="max_tokens")
        result.stop = "tool_use"
        return result


def snapshots(events):
    return [event["turn"] for event in events if event["type"] == "agent_turn"]


def test_a_complete_source_section_reaches_the_observer_before_the_writer_finishes(
    app, client, as_user
):
    p = project(app, client, as_user)
    doc = document(app, p)
    receipt = create(client, as_user, p, question="What is the published price?")
    turn_id = receipt["turn"]["id"]
    received = asyncio.Event()

    async def pause():
        await asyncio.wait_for(received.wait(), STEP_GUARD)

    model = SectionModel(doc.id, after_first=pause)

    async def scenario():
        events = []
        async for event in stream(
            AgentServices(Services(api=app, poll_seconds=2), model), "alice", p, turn_id
        ):
            events.append(event)
            shown = event.get("turn", {})
            sections = shown.get("published_sections", [])
            if sections and not received.is_set():
                assert shown["status"] == "running"
                assert [section["text"] for section in sections] == [model.sections[0]["text"]]
                assert sections[0]["id"] and sections[0]["index"] == 0
                assert sections[0]["kinds"] == ["source"]
                assert sections[0]["references"][0]["document_id"] == doc.id
                assert shown["draft"] == ""
                # The first section is durable while the provider is still blocked.
                served = client.get(
                    f"/projects/{p}/chat/turns/{turn_id}", headers=as_user("alice")
                ).json()
                assert served["turn"]["published_sections"] == sections
                assert served["question"]["answer"] is None
                async with aclosing(
                    stream(
                        AgentServices(Services(api=app, poll_seconds=2), model),
                        "alice",
                        p,
                        turn_id,
                    )
                ) as reconnected:
                    async for resumed in reconnected:
                        if resumed.get("turn", {}).get("published_sections"):
                            assert resumed["turn"]["published_sections"] == sections
                            break
                assert model.composes == 1
                received.set()
        return events

    events = asyncio.run(asyncio.wait_for(scenario(), HANG_GUARD))
    assert received.is_set()
    ended = snapshots(events)[-1]
    assert ended["status"] == "completed"
    sections = ended["published_sections"]
    assert [part["index"] for part in sections] == [0, 1]
    assert len({part["id"] for part in sections}) == 2
    assert [part["text"] for part in sections] == [part["text"] for part in model.sections]
    for shown in snapshots(events):
        published = shown.get("published_sections", [])
        assert published == sections[: len(published)]
    answer = events[-2]["question"]["answer"]["message"]
    assert answer.index(model.sections[0]["text"]) < answer.index(model.sections[1]["text"])
    again = run(app, model, p, turn_id)
    assert snapshots(again)[-1]["published_sections"] == sections
    assert model.composes == 1 and len(model.requests) == 2


@pytest.mark.parametrize("action", ["cancel", "revoke", "delete", "replace", "block"])
def test_running_sections_disappear_from_both_routes_before_an_invalidated_writer_resumes(
    app, client, as_user, action
):
    p = project(app, client, as_user)
    doc = document(app, p)
    actor = "source-section-reader"
    app.state.projects.add_member(p, actor, Role.VIEWER)
    app.state.projects.set_scope(p, actor, DataScope(tables=frozenset()))
    app.state.document_access.set_grant(p, "alice", f"document:{doc.id}", [actor], "Read", None)
    turn = app.state.agent_service.create(
        p,
        actor,
        TurnInput(request_id="source-stream-request-001", question="What is the published price?"),
    )
    invalidated = asyncio.Event()

    async def pause():
        await asyncio.wait_for(invalidated.wait(), STEP_GUARD)

    model = SectionModel(doc.id, after_first=pause)

    async def scenario():
        events = []
        async for event in stream(
            AgentServices(Services(api=app, poll_seconds=2), model), actor, p, turn.id
        ):
            events.append(event)
            if not event.get("turn", {}).get("published_sections") or invalidated.is_set():
                continue
            if action == "cancel":
                stopped = client.post(
                    f"/projects/{p}/chat/turns/{turn.id}/cancel", headers=as_user(actor)
                )
                assert stopped.status_code == 200
            elif action == "revoke":
                app.state.document_access.set_grant(
                    p, "alice", f"document:{doc.id}", [], "Revoked", 1
                )
            elif action == "delete":
                assert (
                    client.delete(
                        f"/projects/{p}/documents/{doc.id}", headers=as_user("alice")
                    ).status_code
                    == 204
                )
            elif action == "replace":
                document(app, p, version=2)
            else:
                app.state.source_knowledge.block(doc, "rejected", "withdrawn extraction")
            # Publication has not reached another provider callback yet. Both HTTP
            # readers must independently enforce cancellation/current source access.
            served = client.get(
                f"/projects/{p}/chat/turns/{turn.id}", headers=as_user(actor)
            ).json()["turn"]
            listed = client.get(
                f"/projects/{p}/chat/conversations/{turn.conversation_id}/turns",
                headers=as_user(actor),
            ).json()["turns"][0]
            assert served["published_sections"] == listed["published_sections"] == []
            if action != "cancel":
                assert served["withheld"] and listed["withheld"]
            invalidated.set()
        return events

    events = asyncio.run(asyncio.wait_for(scenario(), HANG_GUARD))
    assert invalidated.is_set()
    ended = snapshots(events)[-1]
    assert ended["status"] == ("cancelled" if action == "cancel" else "failed")
    assert ended["published_sections"] == []
    assert model.sections[1]["text"] not in json.dumps(events)
    assert events[-2]["question"]["answer"] is None


@pytest.mark.parametrize("failure", ["unknown-reference", "max-tokens"])
def test_an_invalid_final_section_never_becomes_a_completed_source_answer(
    app, client, as_user, failure
):
    p = project(app, client, as_user)
    doc = document(app, p)
    receipt = create(client, as_user, p, question="What is the published price?")
    model = SectionModel(
        doc.id,
        reference="unread-document" if failure == "unknown-reference" else None,
        cut=failure == "max-tokens",
    )
    events = run(app, model, p, receipt["turn"]["id"])
    ended = snapshots(events)[-1]
    assert ended["status"] == "failed"
    assert ended["published_sections"] == []
    assert events[-2]["question"]["answer"] is None
    assert all(shown["draft"] == "" for shown in snapshots(events))
    if failure == "unknown-reference":
        assert model.sections[1]["text"] not in json.dumps(events)


def test_a_source_answer_that_needs_whole_answer_review_keeps_sections_private_until_done(
    app, client, as_user
):
    p = project(app, client, as_user)
    doc = document(app, p)
    receipt = create(client, as_user, p, question="What steps should I follow to find the price?")
    observed_while_writing = []

    async def inspect():
        shown = client.get(
            f"/projects/{p}/chat/turns/{receipt['turn']['id']}", headers=as_user("alice")
        ).json()["turn"]
        observed_while_writing.append(shown)
        assert shown["status"] == "running" and shown["published_sections"] == []

    model = SectionModel(doc.id, after_first=inspect, procedure=True)
    events = run(app, model, p, receipt["turn"]["id"])
    assert observed_while_writing
    assert snapshots(events)[-1]["status"] == "completed"
    assert all(
        shown["published_sections"] == []
        for shown in snapshots(events)
        if shown["status"] != "completed"
    )


class Reviewer:
    """The provider client the answer's review asks: its first answer lacks the number."""

    def __init__(self, document_id):
        self.document_id, self.asked = document_id, 0

    def converse(self, **request):
        assert request["toolConfig"]["tools"][0]["toolSpec"]["name"] == "record_answer_coverage"
        self.asked += 1
        found = {
            "asked": "how many were sold",
            "requested": "The number sold",
            "kind": "quantity",
            "status": "missing" if self.asked == 1 else "complete",
            "references": [] if self.asked == 1 else [self.document_id],
            "reason": "Not answered.",
        }
        block = {"toolUse": {"toolUseId": "r", "name": "x", "input": {"requirements": [found]}}}
        return {
            "usage": {"inputTokens": 1, "outputTokens": 1},
            "output": {"message": {"role": "assistant", "content": [block]}},
        }


class Told(Model):
    """Writes each of `compositions` in turn, section by section, each with what it says of
    procedure_asked."""

    def __init__(self, document_id, *responses, compositions):
        super().__init__(*responses)
        self.client = Reviewer(document_id)
        self.compositions = list(compositions)
        self.shown = []

    async def stream_compose(
        self, model_id, messages, tools, output_tokens, on_section, *, low_latency=False
    ):
        self.shown.append(low_latency)
        sections, said = self.compositions.pop(0)
        for section in sections:
            await on_section(section)
        result = tool("compose_answer", {"sections": sections, **said}, f"c-{len(self.shown)}")
        result.stop = "tool_use"
        return result


def test_an_answer_that_may_cite_an_earlier_document_beside_a_failed_figure_is_shown_when_done(
    app, client, as_user
):
    """The document an earlier turn read is not cited yet while the answer is written: shown
    as it was written, the review of what it cited then had it written again, and the whole
    turn failed as an answer that differs from its published sections."""
    p = project(app, client, as_user)
    doc = document(app, p)
    first = create(client, as_user, p, question="What is the published price?")
    run(app, SectionModel(doc.id), p, first["turn"]["id"])
    price = {"text": "The published price is 10 USD.", "references": [doc.id]}
    unknown = {"text": "The number sold could not be computed.", "references": [doc.id]}
    model = Told(
        doc.id,
        tool("ask", {"question": "How many were sold?"}, "count"),
        tool("begin_answer", {}, "begin"),
        tool("begin_answer", {}, "begin-again"),
        compositions=[([price], {}), ([price, unknown], {})],
    )
    second = create(
        client,
        as_user,
        p,
        nonce="second-question-001",
        conversation_id=first["turn"]["conversation_id"],
        question="At what price, and how many were sold?",
    )
    events = run(app, model, p, second["turn"]["id"])
    ended = snapshots(events)[-1]
    turn = app.state.agent_service.get(p, second["turn"]["id"], "alice")
    assert doc.id in turn.source_revisions and not turn.earlier_results
    assert ended["status"] == "completed", ended.get("error")
    assert model.client.asked == 2 and model.shown == [False, False]
    assert unknown["text"] in turn.text and price["text"] in turn.text


def test_what_was_shown_as_it_was_written_is_never_asked_again(app, client, as_user):
    """The model said no procedure was asked, and said so of the finished answer: what the
    review then finds missing is said after it. What is shown cannot be rewritten."""
    p = project(app, client, as_user)
    doc = document(app, p)
    price = {"text": "The published price is 10 USD.", "references": [doc.id]}
    model = Told(
        doc.id,
        tool("get_document_evidence", {"document_id": doc.id, "segment_index": 0}, "read"),
        tool("begin_answer", {"procedure_asked": False}, "begin"),
        compositions=[([price], {"procedure_asked": True})],
    )
    receipt = create(client, as_user, p, question="At what price, and how many were sold?")
    events = run(app, model, p, receipt["turn"]["id"])
    ended = snapshots(events)[-1]
    assert ended["status"] == "completed", ended.get("error")
    assert model.client.asked == 1 and model.shown == [True]
    turn = app.state.agent_service.get(p, receipt["turn"]["id"], "alice")
    said, missing = turn.text.split("\n\n")
    assert said.endswith(price["text"]) and missing.endswith(": The number sold")
    # A page shows the sections it was sent, not the text: the line is one of them.
    assert [s["text"] for s in ended["published_sections"]] == [price["text"], missing]
    shown = [e["turn"]["published_sections"] for e in events if e["type"] == "agent_turn"]
    assert all(s == ended["published_sections"][: len(s)] for s in shown)


def test_a_review_that_fails_leaves_no_heading_with_nothing_after_it(app, client, as_user):
    """It names no part of the question: a finished answer ended with a section saying only
    that requested parts were not verified yet, and not which."""

    class Failing(Reviewer):
        def converse(self, **request):
            self.asked += 1
            raise RuntimeError("ThrottlingException")

    p = project(app, client, as_user)
    doc = document(app, p)
    price = {"text": "The published price is 10 USD.", "references": [doc.id]}
    model = Told(
        doc.id,
        tool("get_document_evidence", {"document_id": doc.id, "segment_index": 0}, "read"),
        tool("begin_answer", {"procedure_asked": False}, "begin"),
        compositions=[([price], {"procedure_asked": True})],
    )
    model.client = Failing(doc.id)
    receipt = create(client, as_user, p, question="At what price?")
    ended = snapshots(run(app, model, p, receipt["turn"]["id"]))[-1]
    assert ended["status"] == "completed" and model.client.asked == 1
    assert [s["text"] for s in ended["published_sections"]] == [price["text"]]
    # Nor in the text, which is what a copy, a later question and another client read.
    turn = app.state.agent_service.get(p, receipt["turn"]["id"], "alice")
    assert turn.text.rstrip().endswith(price["text"])


def test_a_queued_section_newer_than_the_read_checkpoint_is_rechecked_before_delivery(
    app, client, as_user, monkeypatch
):
    import inspect

    from application.questions.agent_models import PublishedSection
    from knoria_answerer.agent_stream import changed

    p = project(app, client, as_user)
    doc = document(app, p)
    receipt = create(client, as_user, p, question="What is the published price?")
    turn_id = receipt["turn"]["id"]
    # Start from a source-pinned checkpoint whose worker is still holding its lease.
    # No worker executes during the race below; the injected publication represents it.
    run(
        app,
        Model(
            tool("get_document_evidence", {"document_id": doc.id, "segment_index": 0}),
            ModelReply([{"text": "The published price is 10 USD."}]),
        ),
        p,
        turn_id,
    )
    service = app.state.agent_service
    checkpoint = service.get(p, turn_id, "alice")
    checkpoint.status, checkpoint.text, checkpoint.finished_at = "running", "", None
    checkpoint.published_sections = []
    checkpoint.completion_ready = False
    service.save(checkpoint)
    original = service.readable
    injected = False

    async def scenario():
        observer_loop = asyncio.get_running_loop()

        def race(turn, scope=None):
            nonlocal injected
            # Target the stream's direct recheck, not presented()/rescoped() nested
            # checks, so the stream has already read its older durable checkpoint.
            nested = any(frame.function in {"presented", "rescoped"} for frame in inspect.stack())
            if not injected and not nested:
                injected = True
                published = service.get(p, turn.id, "alice")
                published.published_sections = [
                    PublishedSection(
                        id="queued-section:0",
                        index=0,
                        text="This withdrawn section must not be delivered.",
                        kinds=["source"],
                        references=[{"id": doc.id, "kind": "source", "document_id": doc.id}],
                    )
                ]
                service.save(published, project=False)
                app.state.source_knowledge.block(doc, "rejected", "withdrawn extraction")
                asyncio.run_coroutine_threadsafe(changed(published), observer_loop).result(2)
            return original(turn, scope)

        monkeypatch.setattr(service, "readable", race)
        async with aclosing(
            stream(AgentServices(Services(api=app, poll_seconds=2), Model()), "alice", p, turn_id)
        ) as observing:
            async for event in observing:
                if event["type"] == "agent_turn":
                    assert event["turn"]["published_sections"] == []
                    break

    asyncio.run(asyncio.wait_for(scenario(), HANG_GUARD))
    assert injected


@pytest.mark.parametrize("resume", ["same-prefix", "changed-prefix", "calls", "context"])
def test_a_reclaimed_writer_keeps_the_published_prefix_or_fails_without_replacing_it(
    app, client, as_user, resume
):
    from contextlib import suppress
    from datetime import UTC, datetime, timedelta

    from knoria_answerer.agent_stream import _RUNNING

    p = project(app, client, as_user)
    doc = document(app, p)
    receipt = create(client, as_user, p, question="What is the published price?")
    turn_id = receipt["turn"]["id"]
    service = app.state.agent_service

    async def interrupted():
        never_finished = asyncio.Event()
        initial = SectionModel(doc.id, after_first=never_finished.wait)
        async with aclosing(
            stream(AgentServices(Services(api=app, poll_seconds=2), initial), "alice", p, turn_id)
        ) as observing:
            async for event in observing:
                if event.get("turn", {}).get("published_sections"):
                    worker = _RUNNING[turn_id]
                    worker.cancel()
                    with suppress(asyncio.CancelledError):
                        await worker
                    return event["turn"]["published_sections"]
        raise AssertionError("The initial writer never published its first section")

    prefix = asyncio.run(asyncio.wait_for(interrupted(), HANG_GUARD))
    checkpoint = service.get(p, turn_id, "alice")
    assert checkpoint.status == "running" and checkpoint.composition_pending
    checkpoint.lease_until = datetime.now(UTC) - timedelta(seconds=1)
    if resume == "calls":
        checkpoint.limits.model_calls = checkpoint.model_calls
    elif resume == "context":
        checkpoint.limits.context_bytes = 1000
    service.turns.save(checkpoint)

    class Resumed(SectionModel):
        async def stream_compose(
            self, model_id, messages, tools, output_tokens, on_section, *, low_latency=False
        ):
            self.kept_context = json.dumps(messages)
            return await super().stream_compose(
                model_id, messages, tools, output_tokens, on_section, low_latency=low_latency
            )

    resumed = Resumed(doc.id)
    if resume == "changed-prefix":
        resumed.sections[0]["text"] = "A different answer must not replace the published section."
    events = run(app, resumed, p, turn_id)
    assert resumed.requests == []
    ended = snapshots(events)[-1]
    if resume in {"calls", "context"}:
        assert resumed.composes == 0
        assert ended["status"] == "failed" and ended["published_sections"] == []
        assert events[-2]["question"]["answer"] is None
        return
    assert prefix[0]["text"] in resumed.kept_context
    assert resumed.composes == 1
    if resume == "changed-prefix":
        assert ended["status"] == "failed" and ended["published_sections"] == []
        assert resumed.sections[0]["text"] not in json.dumps(events)
    else:
        assert ended["status"] == "completed"
        assert ended["published_sections"][:1] == prefix
        assert [part["text"] for part in ended["published_sections"]] == [
            part["text"] for part in resumed.sections
        ]
