"""Questions asked of the deployed stack, why the QuerySpec passed them on, and where
their time went."""

import argparse
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ops import Commands

if TYPE_CHECKING:
    from application.projects.access import Role
    from application.projects.repository import ProjectRepository
    from application.questions.knowledge_path import QuestionKnowledge
    from application.questions.timeline import Timeline
    from core.knowledge.model import KnowledgeSnapshot


def add(commands: Commands) -> None:
    ask = commands.add_parser("ask")
    ask.add_argument("project_id")
    ask.add_argument("questions", nargs="+")
    ask.add_argument("--as", dest="asker", help="the member who asks (default: the owner)")
    ask.set_defaults(handler=ask_questions)
    passed = commands.add_parser("fallthroughs")
    passed.add_argument("project_id", nargs="?", help="none: every project")
    passed.add_argument("--merge", action="store_true", help="gather shape names with the model")
    passed.add_argument("--since", default="7d", help="7d, 24h, or an ISO time")
    passed.add_argument("--code", default="*", help="refusal codes, a glob: plan.* for the plan's")
    passed.set_defaults(handler=fallthroughs_report)
    timed = commands.add_parser(
        "timeline", help="where the time of a question, or of an agent's turn, went"
    )
    timed.set_defaults(handler=question_timeline)
    followed = commands.add_parser(
        "knowledge-path", help="where each definition went on a question's way to its answer"
    )
    followed.set_defaults(handler=question_knowledge)
    for traced in (timed, followed):
        traced.add_argument("project_id", nargs="?")
        traced.add_argument("id", nargs="?", help="the question, or the turn and all it asked")
        traced.add_argument("--traces", nargs="+", type=Path, help="kept traces, as files, instead")
        traced.add_argument("--json", action="store_true")


def ask_questions(args: argparse.Namespace) -> None:
    import uuid

    from knoria_ops import deployed_function, deployed_settings, invoke

    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.question_store import DynamoQuestionRepository
    from adapters.persistence.repository import DynamoProjectRepository
    from application.projects.access import Role
    from application.questions.question_store import Question

    settings = deployed_settings()
    questions = DynamoQuestionRepository(
        settings.table_name, S3ArtifactStore(settings.artifact_bucket)
    )
    asker = args.asker or owner(DynamoProjectRepository(settings.table_name), args.project_id, Role)
    worker = deployed_function("OperatorWorker")
    for text in args.questions:
        now = datetime.now(UTC)
        question = Question(
            id=f"question-{now:%Y%m%d%H%M%S}-{uuid.uuid4().hex[:6]}",
            project_id=args.project_id,
            question=text,
            asked_by=asker,
            asked_at=now,
            status="running",
        )
        questions.put(question)
        # Synchronously, so the answer can be printed; the API invokes without waiting.
        invoke(worker, {"action": "ask", "project_id": args.project_id, "question_id": question.id})
        answered = questions.get(args.project_id, question.id)
        assert answered is not None  # put above
        print(json.dumps(answered.model_dump(mode="json"), ensure_ascii=False, indent=1))


def question_timeline(args: argparse.Namespace) -> None:
    """Each moment counted once, under what went on in it (application.questions.timeline).
    Read only."""
    from application.questions.timeline import timeline

    line = timeline(asked_traces(args))
    print(line.model_dump_json(indent=1) if args.json else "\n".join(told(line)))


def question_knowledge(args: argparse.Namespace) -> None:
    """Each definition a question found, was shown or used, and where one was lost
    (application.questions.knowledge_path). Read only. From files alone the items are said
    by their keys: the names are the project's knowledge's."""
    from application.questions.knowledge_path import knowledge_path
    from core.query.knowledge_use import GIVEN, USED

    traces = asked_traces(args)
    versions = [
        s["version"] for t in traces for s in t.get("spans", []) if s["kind"] in (GIVEN, USED)
    ]
    snapshot, words = (
        knowledge_of(args.project_id, max(versions)) if args.project_id and versions else (None, [])
    )
    found = knowledge_path(traces, snapshot, words)
    if not found:
        raise SystemExit("no trace here says what its question read (asked before it was kept)")
    if args.json:
        print(json.dumps([q.model_dump(mode="json") for q in found], ensure_ascii=False, indent=1))
        return
    for q in found:
        print("\n".join(followed_lines(q)))


def asked_traces(args: argparse.Namespace) -> list[dict[str, Any]]:
    if args.traces:
        return [json.loads(path.read_text()) for path in args.traces]
    if args.project_id and args.id:
        return kept_traces(args.project_id, args.id)
    raise SystemExit("a project and a question, or --traces")


def knowledge_of(project: str, number: int) -> tuple[KnowledgeSnapshot | None, list[str]]:
    """The version of the knowledge a question was read on, and the words its documents
    define beside it; none when that version is gone."""
    from knoria_ops import deployed_settings

    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.expansion_store import DynamoExpansionReader
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from application.knowledge.document_definitions import pending
    from application.knowledge.knowledge_store import find_version, load_snapshot

    settings = deployed_settings()
    version = find_version(DynamoKnowledgeRepository(settings.table_name), project, number)
    if version is None:
        return None, []
    snapshot = load_snapshot(S3ArtifactStore(settings.artifact_bucket), version)
    return snapshot, [d.word for d in pending(DynamoExpansionReader(settings.table_name), project)]


def followed_lines(q: QuestionKnowledge) -> list[str]:
    index = "" if q.indexed is None else f", its search index of v{q.indexed}"
    index += ", not all of it found yet" if q.unseen else ""
    out = [
        f"question {q.question_id}  knowledge v{q.version}{index}  answered by "
        f"{q.answered_by or 'none'}"
    ]
    out += [
        f"  {p.path:<9} shown {p.metrics} metrics, {p.terms} terms, {p.tables} tables"
        + ("" if p.linked else " (the whole catalog)")
        + (f"  left out: {', '.join(p.dropped)}" if p.dropped else "")
        for p in q.prompts
    ]
    out += [
        f"  {i.found or '-':<8} shown {', '.join(i.given) or 'nowhere':<24} "
        f"{', '.join(i.used) or 'not used'}"
        + (f" ({', '.join(i.why)})" if i.why else "")
        + (f"  LOST at the {i.lost}" if i.lost else "")
        + ("  said otherwise now" if i.changed else "")
        + f"  {i.name or i.key}"
        for i in q.items
    ]
    return [*out, f"  {q.unused} more shown, found by nothing and not used"]


def kept_traces(project: str, asked: str) -> list[dict[str, Any]]:
    """The traces kept of the question `asked` and its parts, or of the turn and every
    question it asked."""
    import boto3
    from knoria_ops import deployed_settings

    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.question_store import DynamoQuestionRepository

    settings = deployed_settings()
    store, pages = (
        S3ArtifactStore(settings.artifact_bucket),
        boto3.client("s3").get_paginator("list_objects_v2"),
    )

    def of(identity: str) -> list[dict[str, Any]]:
        kept = pages.paginate(
            Bucket=settings.artifact_bucket,
            Prefix=f"projects/{project}/questions/{identity}/traces/",
        )
        return [json.loads(store.get_json(i["Key"])) for p in kept for i in p.get("Contents", [])]

    found = of(asked)
    if not found:
        raise SystemExit(f"{asked}: no trace kept")
    questions = DynamoQuestionRepository(settings.table_name, store)
    under = [
        q.id
        for q in questions.in_conversation(project, found[0]["conversation_id"])
        if q.id != asked and asked in (q.agent_turn_id, q.parent_id)
    ]
    return [*found, *(trace for identity in under for trace in of(identity))]


def told(line: Timeline) -> list[str]:
    """The timeline in lines, in seconds from its start."""

    def s(ms: float | None) -> str:
        return "-" if ms is None else f"{ms / 1000:.1f}"

    out = [f"{s(line.wall_ms)}s = " + " + ".join(f"{k} {s(v)}" for k, v in line.doing.items())]
    for q in line.questions:
        out += [
            f"question {q.question_id}  {s(q.start_ms)} to {s(q.end_ms)}  {q.outcome}"
            + (f"  a part, began {s(q.waited_ms)} after the split" if q.waited_ms else ""),
            f"  ready {s(q.ready_ms)}  checked {s(q.checked_ms)}  chosen {s(q.chosen_ms)}  "
            f"kept {s(q.kept_ms)}  paths ended {s(q.paths_ended_ms)}",
            f"  two paths at once {s(q.together_ms)}  held for a path nobody read {s(q.held_ms)}",
        ]
        out += [
            f"    {p.path:<9} {s(p.start_ms):>6} to {s(p.end_ms):>6}  model {s(p.model_ms):>5}"
            f"  sql {s(p.sql_ms):>5}  attempt {p.attempt}  {p.outcome}"
            for p in q.paths
        ]
    out.append("model calls")
    out += [
        f"  {s(m.start_ms):>6} +{s(m.elapsed_ms):>5}  {m.path or '-':<9} {m.purpose:<16}"
        f" in {m.input_tokens:>7,} (cached {m.cached_tokens:,})  out {m.output_tokens:>6,}"
        f"  {m.stop}"
        for m in line.model_calls
    ]
    out.append("queries")
    out += [
        f"  {s(q.start_ms):>6} +{s(q.elapsed_ms):>5}  {q.path or '-':<9} {q.purpose or 'answer':<8}"
        f" queued {s(q.queued_ms)}  engine {s(q.engine_ms)}  scanned "
        + ("-" if q.scanned_bytes is None else f"{q.scanned_bytes:,}")
        + ("  failed" if q.failed else "")
        for q in line.queries
    ]
    return out


def owner(projects: ProjectRepository, project_id: str, role: type[Role]) -> str:
    """The project's first owner: a question is answered within its asker's membership and
    scope, and a sub that is no member is refused, so ops asks as a member."""
    owners: list[str] = sorted(m.sub for m in projects.members(project_id) if m.role == role.OWNER)
    if not owners:
        raise SystemExit(f"{project_id}: no owner to ask as; pass --as <member sub>")
    return owners[0]


def since_ms(value: str, now: float) -> int:
    """`--since` as epoch milliseconds: N days (7d), N hours (24h), or an ISO time."""
    if value[:-1].isdigit() and value[-1] in "dh":
        hours = int(value[:-1]) * (24 if value[-1] == "d" else 1)
        return int((now - hours * 3600) * 1000)
    return int(datetime.fromisoformat(value).timestamp() * 1000)


def fallthroughs_report(args: argparse.Namespace) -> None:
    """The questions the QuerySpec passed on, gathered by why (application.questions.fallthroughs):
    what it should learn next, the plan's refusals and crashes by code (--code plan.*).
    Read only."""
    from knoria_ops import asked_questions

    from application.questions.fallthroughs import report as fallthrough_report

    asked = asked_questions(args.project_id, since_ms(args.since, time.time()))
    merge = None
    if args.merge:
        from model_account import as_profile

        from adapters.models.bedrock import model_client
        from application.settings import get_settings as deployed_settings
        from core.query.shapes import merge_shapes

        as_profile()

        def merge(shapes: list[str]) -> dict[str, str]:
            return merge_shapes(shapes, model_client(), deployed_settings().llm_model_id)

    gathered = fallthrough_report(
        sorted(asked, key=lambda q: q.asked_at, reverse=True), merge=merge, code=args.code
    )
    print(f"{gathered.passed_on} of {gathered.asked} questions since {args.since} were passed on")
    for group in gathered.groups:
        answered = ", ".join(f"{k or 'none'} {v}" for k, v in group.answered_by.items())
        print(
            f"{group.count:>4}  {group.kind:<10} {group.code or '-':<20} {group.name or '-'}"
            f"  ({answered})"
        )
        for example in group.examples[:3]:
            print(f"        {example.question_id}  {example.question}")
