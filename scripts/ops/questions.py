"""Questions asked of the deployed stack, and why the QuerySpec passed them on."""

import argparse
import json
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from ops import Commands

if TYPE_CHECKING:
    from application.projects.access import Role
    from application.projects.repository import ProjectRepository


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
    worker = deployed_function("AnalysisWorker")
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


def owner(projects: ProjectRepository, project_id: str, role: type[Role]) -> str:
    """The project's first owner: a question is answered within its asker's membership and
    scope, and a sub that is no member is refused (7b9fc918f), so ops asks as a member."""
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
