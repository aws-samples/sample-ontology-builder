"""A person's edits to a project's knowledge decided outside the web, applied through the
same code as the API: a metric's proposal accepted, edits from a file."""

import argparse
import json
import sys
from datetime import UTC, datetime
from typing import Any

from ops import Commands


def add(commands: Commands) -> None:
    accept = commands.add_parser("accept-proposal")
    accept.add_argument("project_id")
    accept.add_argument("metric")
    accept.add_argument("--by", default="ops")
    accept.set_defaults(handler=accept_proposal)
    applying = commands.add_parser("apply-edits")
    applying.add_argument("project_id")
    applying.add_argument("edits", help='JSON: {"changes": [...]} or {"edit": {...}}')
    applying.add_argument("--title", required=True, help="the change set's title: why")
    applying.add_argument("--by", default="ops")
    applying.add_argument(
        "--check", action="store_true", help="applied to the active version in memory only"
    )
    applying.set_defaults(handler=apply_edits)


def published(settings: Any) -> Any:
    """What follows a version these edits publish, as in the API: its graph loaded, its words
    in the project's other languages started in the worker."""
    from adapters.execution.question_starters import graph_loader
    from adapters.execution.translation import translation_starter
    from adapters.persistence.repository import DynamoProjectRepository
    from application.knowledge.translation import after_publish
    from application.projects.repository import knowledge_languages

    projects = DynamoProjectRepository(settings.table_name)
    return after_publish(
        graph_loader(settings.graph_loader_function_name),
        translation_starter(settings.source_function_name),
        lambda project_id: knowledge_languages(projects, project_id),
    )


def accept_proposal(args: argparse.Namespace) -> None:
    """Take the definition an analysis proposed for a metric, as an editor's change set
    applied through the same code as the API: a new version, loaded into the graph."""
    from knoria_ops import deployed_settings

    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.change_store import DynamoChangeRepository
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from application.knowledge.change_store import new_change_set
    from application.knowledge.knowledge_store import load_snapshot
    from core.knowledge.edit import ProposalAccept
    from knoria_api.edit_verification import proposals_verified
    from knoria_api.knowledge_changes import apply_sets

    settings = deployed_settings()
    knowledge = DynamoKnowledgeRepository(settings.table_name)
    artifacts = S3ArtifactStore(settings.artifact_bucket)
    changes = DynamoChangeRepository(settings.table_name)
    active = knowledge.active(args.project_id)
    if active is None:
        sys.exit(f"{args.project_id} has no active knowledge version")
    snapshot = load_snapshot(artifacts, active)
    metric = next(m for m in snapshot.metrics if m.id == args.metric)
    if metric.proposed is None:
        sys.exit(f"{args.metric} has no proposal waiting")
    change = new_change_set(
        args.project_id,
        [ProposalAccept(metric=args.metric)],
        title=f"분석 제안 반영: {metric.label}",
        author=args.by,
        base_version=snapshot.version,
        origin="ops",
    )
    changes.put(change)
    [applied] = apply_sets(
        published(settings),
        knowledge,
        artifacts,
        [change],
        args.by,
        # The analysis verified the proposal as it made it: nothing else is applied.
        proposals_verified,
    )
    changes.put(applied)
    print(f"{args.metric}: v{snapshot.version} -> v{applied.applied_version} ({applied.id})")


def apply_edits(args: argparse.Namespace) -> None:
    """A person's edits decided outside the web (a ruling the user gave), as an editor's
    change set applied through the same code as the API: recorded, a new version,
    loaded into the graph. A metric edited needs the API's verification (its SQL run):
    refused here."""
    from pathlib import Path

    from knoria_ops import deployed_settings
    from pydantic import TypeAdapter

    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.change_store import DynamoChangeRepository
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from application.knowledge.change_store import new_change_set
    from application.knowledge.knowledge_store import load_snapshot
    from core.knowledge.edit import Change, apply_changes
    from core.knowledge.verify import edited_metrics
    from knoria_api.knowledge_changes import apply_sets

    given = json.loads(Path(args.edits).read_text(encoding="utf-8"))
    edits = TypeAdapter(list[Change]).validate_python(
        stamped_edits(given, args.title, args.by, datetime.now(UTC))
    )
    settings = deployed_settings()
    knowledge = DynamoKnowledgeRepository(settings.table_name)
    artifacts = S3ArtifactStore(settings.artifact_bucket)
    active = knowledge.active(args.project_id)
    if active is None:
        sys.exit(f"{args.project_id} has no active knowledge version")
    snapshot = load_snapshot(artifacts, active)

    def no_metrics(before: Any, after: Any) -> Any:
        if edited := edited_metrics(before, after):
            metrics = ", ".join(m.id for m in edited)
            sys.exit(f"edits a metric ({metrics}): apply it through the API")
        return after

    no_metrics(snapshot, apply_changes(snapshot, edits))  # raises EditError when wrong
    if args.check:
        print(f"{len(edits)} edit(s) apply to v{snapshot.version}; nothing published")
        return
    changes = DynamoChangeRepository(settings.table_name)
    change = new_change_set(
        args.project_id,
        edits,
        title=args.title,
        author=args.by,
        base_version=snapshot.version,
        origin="ops",
    )
    changes.put(change)
    [applied] = apply_sets(
        published(settings),
        knowledge,
        artifacts,
        [change],
        args.by,
        no_metrics,
    )
    changes.put(applied)
    print(f"v{snapshot.version} -> v{applied.applied_version} ({applied.id})")


def stamped_edits(given: dict[str, Any], title: str, by: str, now: datetime) -> list[Any]:
    """apply-edits' file ({"changes": [...]} or {"edit": {...}}) as its changes, a term
    added stamped with who taught it and when (as the API stamps a person's), where the
    file does not say."""
    raw = [dict(c) for c in (given["changes"] if "changes" in given else [given["edit"]])]
    stamp = {"source": f"ops:{title}", "added_by": by, "added_at": now.isoformat()}
    for one in raw:
        if one.get("kind") == "term.add":
            one["term"] = {**stamp, **one["term"]}
    return raw
