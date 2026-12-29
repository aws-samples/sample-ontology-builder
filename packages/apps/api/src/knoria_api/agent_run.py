"""One agent turn run: the first-screen agent's tools bound to a backend, its sources rechecked.

The answerer runs a person's turn here (knoria_answerer.agent_stream), and a reference
evaluation runs its private turns here (knoria_api.evaluation_agent): the same loop,
prompts and MCP tools, over whichever backend's stores it is given.
"""

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from fastapi import FastAPI
from mcp_contract.agent import ModelTools
from mcp_contract.documents import revision, version_revision

from application.documents.document_store import load_analysis
from application.knowledge.knowledge_store import same_knowledge
from application.questions.agent_context import size
from application.questions.agent_figures import EARLIER_BYTES, EARLIER_TURNS, earlier_results
from application.questions.agent_loop import AgentLoop, AgentModel
from application.questions.agent_models import AgentTurn
from application.questions.agent_service import AgentService
from application.questions.agent_steps import step_to
from application.questions.agent_words import untrusted
from application.refusals import Refused
from core.documents.texts import pins
from knoria_api.agent_intake import AgentBinding
from knoria_api.auth import Principal
from knoria_api.mcp_bridge import project_client


def validate_sources(state: Any, turn: AgentTurn) -> None:
    """The host rechecks evidence at model, stream and final publication boundaries.

    Its reads are in two rounds, each read at once: the collections the turn read, the
    documents, the reader's access and the block listing; then the documents' collection
    heads and their pending imports. It runs at every check of a turn (each published
    section's among them), and read one after another its eight or so round trips were
    most of a section's delay (1-6 s a check at 50-1,500 ms a read)."""
    store = state.source_knowledge
    project = turn.project_id
    access = getattr(state, "document_access", None)
    with ThreadPoolExecutor(max_workers=8) as reads:
        read = {
            collection_id: (
                reads.submit(store.collections.get, project, collection_id),
                reads.submit(store.collections.get_import, project, import_id),
            )
            for collection_id, import_id in turn.collection_revisions.items()
        }
        if turn.source_revisions:
            found = reads.submit(state.documents.get_many, project, list(turn.source_revisions))
            permitted = reads.submit(access.policy, project, turn.user) if access else None
            # One fresh, strongly consistent listing per validation boundary replaces two
            # record reads for every document. Nothing is cached across a model/tool boundary.
            listed = reads.submit(store.blocking, project)
        for collection_id, import_id in turn.collection_revisions.items():
            head, imported = (future.result() for future in read[collection_id])
            if (
                head is None
                or imported is None
                or imported.phase == "cancelled"
                or import_id not in {head.active_import, head.pending_import}
            ):
                raise Refused(409, "답변에 사용한 자료 묶음이 삭제되거나 철회되었습니다.")
        if not turn.source_revisions:
            return
        documents = {document.id: document for document in found.result()}
        collections = sorted({d.source.collection_id for d in documents.values() if d.source})
        heads = dict(
            zip(
                collections,
                reads.map(
                    lambda collection: store.collections.get(project, collection), collections
                ),
                strict=True,
            )
        )
        pending = sorted({h.pending_import for h in heads.values() if h and h.pending_import})
        imports = dict(
            zip(
                pending,
                reads.map(
                    lambda import_id: store.collections.get_import(project, import_id), pending
                ),
                strict=True,
            )
        )
        policy = permitted.result() if permitted else None
        blocking = listed.result()

    def validate(document_id: str) -> None:
        pin = turn.source_revisions[document_id]
        document = documents.get(document_id)
        if document is not None and policy is not None and not policy.allows(document):
            raise Refused(409, "답변에 사용한 자료의 읽기 권한이 바뀌었습니다.")
        if document is None or (document.source and not store.visible(document, heads, imports)):
            raise Refused(
                409, "답변에 사용한 자료가 삭제되거나 철회되었습니다. 다시 질문해 주세요."
            )
        if document.previous_publication:
            document = document.model_copy(
                update={
                    **document.previous_publication.model_dump(),
                    "sha256": document.previous_publication.sha256,
                    "file_version": document.previous_publication.file_version,
                    "status": "analyzed",
                }
            )
        version = pin.get("analysis_version")
        if pin.get("historical"):
            if (
                version is None
                or document.analysis_version is None
                or version > document.analysis_version
            ):
                raise Refused(409, "선택한 과거 자료 버전을 사용할 수 없습니다.")
            try:
                analysis = load_analysis(
                    state.document_files, turn.project_id, document_id, version
                )
            except Exception as error:
                raise Refused(409, "선택한 과거 자료 버전을 사용할 수 없습니다.") from error
            # Its words prepared in more languages since are the same analysis
            # (core.documents.texts.meaning_revision), as is one a release before
            # pinned by its whole digest, unchanged; anything else it says is not.
            if not pins(analysis.model_dump(mode="json"), pin.get("analysis_revision")) or (
                not pin.get("claims_withheld") and blocking.blocked(document)
            ):
                raise Refused(409, "선택한 과거 자료의 내용이나 판단이 바뀌었습니다.")
            return
        publication = pin.get("publication_revision")
        stamp = (
            version_revision(document.model_dump(mode="json"), version)
            if (publication or pin.get("revision_kind") == "analysis") and version is not None
            else revision(document.model_dump(mode="json"))
        )
        if (
            (version is not None and document.analysis_version != version)
            or ((publication or pin.get("source_revision")) not in (None, stamp))
            or (not pin.get("claims_withheld") and blocking.blocked(document))
        ):
            raise Refused(
                409, "답변에 사용한 자료의 버전이나 판단이 바뀌었습니다. 다시 질문해 주세요."
            )

    # Metadata only, shared collection reads once, bounded parallel block checks.
    with ThreadPoolExecutor(max_workers=min(8, len(turn.source_revisions))) as pool:
        list(pool.map(validate, turn.source_revisions))


def results_of(
    state: Any,
    turn: AgentTurn,
    question: dict[str, Any],
    calculated: Sequence[dict[str, Any]],
    room: int,
) -> list[dict[str, Any]]:
    """The data results of an earlier turn (`question`, as the person sees it), for `turn`
    to read and to be held to: what the earlier turn said of them may be wrong, and the
    person saying so is no result to correct it from. One computed before the project's
    definitions changed is marked."""
    parts = set(question.get("parts") or [])
    asked = [
        q for q in calculated if q.get("agent_turn_id") == question["id"] or q["id"] in parts
    ] or [question]
    found = earlier_results(turn.project_id, asked, room)
    versions = {q["id"]: (q.get("answer") or {}).get("knowledge_version") for q in asked}
    for result in found:
        version = versions[result["question_id"]]
        turn.earlier_results[result["question_id"]] = version
        if version != turn.knowledge_version and not same_knowledge(
            state.knowledge, turn.project_id, version, turn.knowledge_version
        ):
            result["definitions_changed_since"] = True
    return found


def earlier_context(
    state: Any,
    turn: AgentTurn,
    questions: list[dict[str, Any]],
    calculated: Sequence[dict[str, Any]] = (),
) -> list[dict[str, Any]]:
    """History stays on screen; only usable evidence enters a new model context. The newest
    turns' data results come with their words (`calculated`: every data question of the
    conversation, as this person may see it)."""
    result: list[dict[str, Any]] = []
    room, turns = EARLIER_BYTES, 0
    for question in reversed(questions[-6:]):
        previous = state.agent_service.turns.get(turn.project_id, question["id"])
        if previous is not None:
            if previous.user != turn.user or previous.conversation_id != turn.conversation_id:
                continue
            if any(
                id in turn.source_revisions and pin != turn.source_revisions[id]
                for id, pin in previous.source_revisions.items()
            ):
                continue
            if any(
                id in turn.collection_revisions and imported != turn.collection_revisions[id]
                for id, imported in previous.collection_revisions.items()
            ):
                continue
            candidate = turn.model_copy(
                update={
                    "source_revisions": {**previous.source_revisions, **turn.source_revisions},
                    "collection_revisions": {
                        **previous.collection_revisions,
                        **turn.collection_revisions,
                    },
                }
            )
            try:
                validate_sources(state, candidate)
            except Refused:
                continue
            turn.source_revisions = candidate.source_revisions
            turn.collection_revisions = candidate.collection_revisions
        entry = {
            "question": question["question"],
            "answer": (question.get("answer") or {}).get("message", "")[:2000],
        }
        if turns < EARLIER_TURNS and (found := results_of(state, turn, question, calculated, room)):
            entry["results"] = found
            room, turns = room - size(found), turns + 1
        result.append(entry)
    return list(reversed(result))


def read_in_turn(state: Any, turn: AgentTurn) -> list[str]:
    """What the model of `turn` has read of the documents (document:<id>,
    collection:<id>:<import>): those its own tools read, in this turn and in those before it,
    all that the knowledge it reads says of them, and what its conversation's questions were
    answered with (QuestionRunner.read_by)."""
    project = turn.project_id
    read = state.question_runner.conversation_read(
        project,
        turn.conversation_id,
        state.projects.scope_of(project, turn.user),
        [turn.knowledge_version or 0],
    )
    return [
        *read,
        *(f"document:{id}" for id in turn.source_revisions),
        *(f"collection:{id}:{held}" for id, held in turn.collection_revisions.items()),
    ]


async def run_turn(
    api: FastAPI,
    agent: AgentService,
    model: AgentModel,
    turn: AgentTurn,
    *,
    poll_seconds: float,
    changed: Callable[[AgentTurn], Awaitable[None]] | None = None,
    record_trace: Callable[[Any], None] | None = None,
    plan_ahead: bool = False,
) -> None:
    """Run claimed `turn` to its end with `model`: its tools are the shared MCP tools over
    `api`'s stores, bound to the turn's person, project and recorded calls."""
    binding = AgentBinding(agent, turn)
    async with project_client(
        api, Principal(turn.user, turn.user), turn.project_id, agent=binding
    ) as client:
        loop: AgentLoop

        async def coverage(t: AgentTurn) -> dict[str, Any]:
            from adapters.models.answer_coverage import needed, review_coverage
            from core.query.execution_trace import span

            provider = getattr(model, "client", None)
            if provider is None or not needed(t):
                return {}
            if t.model_calls >= t.limits.model_calls:
                return {"state": "unverified", "requirements": []}
            t.model_calls += 1
            step_to(t, "checking_answer")
            await loop.checkpoint(t)
            try:
                with span("answer.coverage"):
                    result = await asyncio.to_thread(
                        review_coverage,
                        provider,
                        t.model_id,
                        t,
                        metered=getattr(model, "engine", None) is not None,
                    )
                tokens = result.pop("tokens", {})
                t.input_tokens += sum(value for key, value in tokens.items() if key != "output")
                t.output_tokens += tokens.get("output", 0)
                cost = result.pop("usd", None)
                t.model_usd = (
                    t.model_usd + cost if t.model_usd is not None and cost is not None else None
                )
                return result
            except Exception:
                t.model_usd = None
                return {"state": "unverified", "requirements": []}

        async def check(t: AgentTurn) -> None:
            await loop.check(t)

        async def checkpoint(t: AgentTurn) -> None:
            await loop.checkpoint(t)

        def bind(call: Any) -> None:
            binding.call = call

        async def same(t: AgentTurn, version: int | None) -> bool:
            return await asyncio.to_thread(
                same_knowledge, api.state.knowledge, t.project_id, t.knowledge_version, version
            )

        async def read(t: AgentTurn) -> list[str]:
            return await asyncio.to_thread(read_in_turn, api.state, t)

        tools = ModelTools(
            client, bind, check, checkpoint, poll_seconds=poll_seconds, same=same, read=read
        )

        async def sources(t: AgentTurn) -> None:
            await asyncio.to_thread(validate_sources, api.state, t)

        from adapters.models.answer_coverage import needed as needs_coverage

        loop = AgentLoop(
            agent,
            model,
            tools,
            changed=changed,
            validate_sources=sources,
            record_trace=record_trace,
            review_coverage=coverage,
            can_publish_sections=lambda t: not needs_coverage(t, unwritten=True),
        )
        # A reviewed batch contains its exact questions and replies. It runs only
        # host tools, so unrelated conversation/model evidence is neither needed nor
        # inherited. The loop still checks its scope and any already pinned sources.
        if not turn.messages and not turn.reply_batch:
            # Discovery is independent of the conversation. Overlap these required
            # reads; ModelTools keeps the schemas for the loop's later access.
            # Collect both outcomes so a failed read leaves no sibling running after
            # this private MCP session closes. Neither result starts a model call.
            history, schemas = await asyncio.gather(
                client.data("conversation", turn.conversation_id),
                tools.schemas(),
                return_exceptions=True,
            )
            if isinstance(history, BaseException):
                raise history
            if isinstance(schemas, BaseException):
                raise schemas
            # Reuse the scoped conversation read. Even a withheld earlier turn, or a
            # child from a previous split, rules out starting a speculative question.
            if (
                plan_ahead
                and turn.opening
                and all(q["id"] == turn.id for q in history["questions"])
            ):
                loop.plan_ahead = getattr(api.state.question_starter, "ahead", None)
            internal = {
                part
                for q in history["questions"]
                if q.get("status") == "chat" and q.get("parts")
                for part in q["parts"]
            }
            previous = await asyncio.to_thread(
                earlier_context,
                api.state,
                turn,
                [
                    q
                    for q in history["questions"]
                    if q["id"] != turn.id
                    and q["id"] not in internal
                    and not q.get("agent_turn_id")
                    and not q.get("parent_id")
                    and not q.get("withheld")
                ],
                [
                    q
                    for q in history["questions"]
                    if (q.get("agent_turn_id") or q["id"] in internal or q.get("parent_id"))
                    and not q.get("withheld")
                ],
            )
            turn.messages = [
                {
                    "role": "user",
                    "content": [
                        {
                            "text": (
                                f"Calendar reference day: {turn.reference_day} (Asia/Seoul). "
                                "Resolve relative periods from this day. The data's newest "
                                "date describes availability, not today's date."
                            )
                        },
                        {"text": untrusted({"earlier_conversation": previous})},
                        {"text": turn.question},
                    ],
                }
            ]
        await loop.run(turn)
