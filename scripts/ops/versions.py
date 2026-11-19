"""A project's knowledge versions: listed and diffed, two evaluations compared, the person
edits a candidate lost (carried), and a version promoted or discarded."""

import argparse
import json
import os
import sys
from typing import TYPE_CHECKING, Any

from ops import Commands

if TYPE_CHECKING:
    from application.knowledge.knowledge_store import KnowledgeVersion


def add(commands: Commands) -> None:
    for name in ("promote", "discard"):
        decide = commands.add_parser(name)
        decide.add_argument("project_id")
        decide.add_argument("version", type=int)
        decide.add_argument("--reason", required=True)
        decide.add_argument("--by", default="ops")
        decide.add_argument(
            "--evaluation", action="append", default=[], help="an evaluation or probe report key"
        )
        if name == "discard":
            decide.add_argument(
                "--measurement-defect",
                action="store_true",
                help="its measurements (sizes, bounds) were wrong: drop its scan-floor samples",
            )
        if name == "promote":
            decide.add_argument(
                "--force", action="store_true", help="drop versions published since it was made"
            )
            decide.add_argument(
                "--meant",
                action="store_true",
                help="the confirmed answers it breaks or changes are meant (refused without)",
            )
            decide.add_argument(
                "--compare",
                nargs=2,
                metavar=("ACTIVE_KEY", "CANDIDATE_KEY"),
                help="the two evaluations' S3 keys, compared and kept with the promotion",
            )
            decide.add_argument(
                "--other-days",
                action="store_true",
                help="the compared runs were asked on different days (kept with the decision)",
            )
            decide.add_argument(
                "--other-builds",
                action="store_true",
                help="the compared runs ran on different builds (kept with the decision)",
            )
        decide.set_defaults(handler=decide_version)
    carried = commands.add_parser(
        "carried", help="the person edits of the active version a candidate lost (exit 1)"
    )
    carried.add_argument("project_id")
    carried.add_argument("active", type=int)
    carried.add_argument("candidate", type=int)
    carried.set_defaults(handler=carried_edits)
    comparing = commands.add_parser("compare-versions")
    comparing.add_argument(
        "--other-days", action="store_true", help="compare runs asked on different days"
    )
    comparing.add_argument(
        "--other-builds", action="store_true", help="compare runs of different builds"
    )
    comparing.add_argument("project_id")
    comparing.add_argument("active_report", help="a report file, or its S3 key")
    comparing.add_argument("candidate_report", help="a report file, or its S3 key")
    comparing.set_defaults(handler=compare_versions)
    listing = commands.add_parser("versions")
    listing.add_argument("project_id")
    listing.set_defaults(handler=list_versions)
    differ = commands.add_parser("diff-versions")
    differ.add_argument("project_id")
    differ.add_argument("before", type=int)
    differ.add_argument("after", type=int)
    differ.set_defaults(handler=diff_knowledge)


def decide_version(args: argparse.Namespace) -> None:
    """promote or discard, as the worker decides it: refused, the run fails saying why."""
    from knoria_ops import deployed_function, invoke

    decided = invoke(
        deployed_function("OperatorWorker"),
        {
            "action": f"{args.command}_version",
            "project_id": args.project_id,
            "version": args.version,
            "reason": args.reason,
            "by": args.by,
            "evaluations": args.evaluation,
            **({"force": True} if getattr(args, "force", False) else {}),
            **({"meant": True} if getattr(args, "meant", False) else {}),
            **({"compare": args.compare} if getattr(args, "compare", None) else {}),
            **({"other_days": True} if getattr(args, "other_days", False) else {}),
            **({"measurement_defect": True} if getattr(args, "measurement_defect", False) else {}),
            **({"other_builds": True} if getattr(args, "other_builds", False) else {}),
        },
    )
    if "refused" in decided:
        sys.exit(f"refused: {decided['refused']}")
    print(json.dumps(decided, ensure_ascii=False, indent=1))


def carried_edits(args: argparse.Namespace) -> None:
    from knoria_ops import deployed_settings

    settings = deployed_settings()
    sys.exit(lost_in_candidate(args.project_id, args.active, args.candidate, settings))


def lost_in_candidate(project_id: str, active: int, candidate: int, settings: Any) -> int:
    """Read only: the person edits of version `active` that `candidate` lost, each named,
    and the concepts it unsettled on unchanged tables (stability.concept_regressions); 1 if
    any (a re-analysis that dropped a person's ruling, or unaligned what was aligned, is
    not handed off)."""
    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from application.knowledge.knowledge_store import find_version, load_snapshot
    from core.knowledge.edit import lost_edits
    from core.knowledge.stability import (
        blocking_drops,
        concept_regressions,
        dropped_bindings,
    )

    repo = DynamoKnowledgeRepository(settings.table_name)
    store = S3ArtifactStore(settings.artifact_bucket)
    snapshots = []
    for number in (active, candidate):
        version = find_version(repo, project_id, number)
        if version is None:
            print(f"v{number} of {project_id} is not found")
            return 1
        snapshots.append(load_snapshot(store, version))
    lost = lost_edits(snapshots[0], snapshots[1])
    print(f"edits v{active} {len(snapshots[0].edits)}, lost in v{candidate} {len(lost)}")
    for said in lost:
        print(f"  LOST {said}")
    # On tables whose data did not change: references unaligned, identities gained.
    unsettled = concept_regressions(snapshots[0], snapshots[1])
    print(f"concepts unsettled on unchanged tables in v{candidate}: {len(unsettled)}")
    for said in unsettled:
        print(f"  UNSETTLED {said}")
    dropped = dropped_bindings(snapshots[0], snapshots[1])
    blocking = blocking_drops(snapshots[0], snapshots[1])
    print(
        f"bindings dropped on unchanged tables in v{candidate}: {len(dropped)}, "
        f"blocking {len(blocking)} (an issuing concept's reference no concept claims)"
    )
    for said in dropped:
        print(f"  {'BLOCKING ' if said in blocking else ''}{said}")
    return 1 if lost or unsettled or blocking else 0


def compare_versions(args: argparse.Namespace) -> None:
    from knoria_ops import deployed_settings

    from adapters.persistence.artifacts import S3ArtifactStore
    from application.questions.comparison import compare_reports, render
    from application.questions.evaluation import EvaluationReport
    from core.knowledge.model import STORED

    artifacts = S3ArtifactStore(deployed_settings().artifact_bucket)

    def read_report(where: str) -> EvaluationReport:
        if os.path.exists(where):
            with open(where, encoding="utf-8") as found:
                text = found.read()
        else:
            text = artifacts.get_json(where)
        return EvaluationReport.model_validate_json(text, context=STORED)

    compared = compare_reports(
        read_report(args.active_report),
        read_report(args.candidate_report),
        active_key=args.active_report,
        candidate_key=args.candidate_report,
        other_days=args.other_days,
        other_builds=args.other_builds,
    )
    if compared.active.version == compared.candidate.version:
        print("warning: both reports are of one version")
    if not all(compared.condition["builds"]):
        print("warning: a report does not say the build it ran on (kept before it was)")
    print("\n".join(render(compared)))


def list_versions(args: argparse.Namespace) -> None:
    """Read only: the versions as the worker keeps them."""
    from knoria_ops import deployed_settings

    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from application.knowledge.knowledge_store import version_status

    knowledge = DynamoKnowledgeRepository(deployed_settings().table_name)
    active = knowledge.active(args.project_id)
    for v in sorted(knowledge.list(args.project_id), key=lambda v: v.version):
        print(version_line(v, version_status(v, active)))


def diff_knowledge(args: argparse.Namespace) -> None:
    """Read only: two versions' snapshots, what changed between them."""
    from knoria_ops import deployed_settings

    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from application.analysis.analysis_store import measured_relationships
    from application.knowledge.knowledge_store import find_version, load_snapshot
    from core.knowledge.diff import diff_versions
    from core.knowledge.diff import render as render_diff

    settings = deployed_settings()
    knowledge = DynamoKnowledgeRepository(settings.table_name)
    artifacts = S3ArtifactStore(settings.artifact_bucket)
    snapshots = []
    for number in (args.before, args.after):
        version = find_version(knowledge, args.project_id, number)
        if version is None:
            sys.exit(f"no knowledge v{number}")
        snapshot = load_snapshot(artifacts, version)
        source_ids = {t.source_id for t in snapshot.tables}
        measured = measured_relationships(
            artifacts, args.project_id, source_ids, snapshot.analysis_runs
        )
        snapshots.append((snapshot, measured))
    (before, measured_before), (after, measured_after) = snapshots
    print("\n".join(render_diff(diff_versions(before, after, measured_before, measured_after))))


def version_line(v: KnowledgeVersion, status: str) -> str:
    """A knowledge version as `versions` lists it, with its last decision when it has one."""
    last = v.decisions[-1] if v.decisions else None
    said = f"  {last.action} by {last.by} {last.at:%Y-%m-%d %H:%M}: {last.reason}" if last else ""
    base = f"v{v.base_version}" if v.base_version else "-"
    return (
        f"v{v.version:<4} {status:<9} {v.created_at:%Y-%m-%d %H:%M}"
        f"  from {base:<5} {v.origin:<36} tables {v.tables} joins {v.joins}"
        f" metrics {v.valid_metrics}/{v.metrics}{said}"
    )
