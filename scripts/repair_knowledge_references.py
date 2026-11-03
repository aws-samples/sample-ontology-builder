"""Preview one project's reference cleanup, prepare a candidate, then explicitly promote.

An offline preview accepts a snapshot (or the API's {snapshot, version} envelope),
including gzip files. Live preview only reads. Preparing requires the version and
digest from that preview; promoting rechecks both the basis and carried knowledge.
"""

import argparse
import gzip
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from application.knowledge.reference_repair import (
    ReferenceRepairPreview,
    ReferenceRepairs,
    preview_snapshot,
)
from core.knowledge.model import STORED, KnowledgeSnapshot

if TYPE_CHECKING:
    from application.knowledge.review_lifecycle import ReviewLifecycle
    from application.settings import Settings


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__)
    commands = result.add_subparsers(dest="command", required=True)
    for name in ("preview", "prepare", "promote"):
        command = commands.add_parser(name)
        command.add_argument("project_id")
        command.add_argument("--out", type=Path, help="write the full JSON receipt here")
        if name == "preview":
            command.add_argument(
                "--snapshot", type=Path, help="offline JSON/JSON.gz; no service connection"
            )
        elif name == "prepare":
            command.add_argument("--expected-version", type=int, required=True)
            command.add_argument("--expected-digest", required=True)
        else:
            command.add_argument("version", type=int)
            command.add_argument("--by", required=True)
            command.add_argument("--reason", required=True)
    return result


def services() -> tuple[Settings, ReferenceRepairs, ReviewLifecycle]:
    from knoria_ops import deployed_settings

    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.change_store import DynamoChangeRepository
    from adapters.persistence.expansion_store import DynamoExpansionRepository
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from application.knowledge.expansion_registry import ExpansionRegistry
    from application.knowledge.review_lifecycle import attach_review_lifecycle

    settings = deployed_settings()
    artifacts = S3ArtifactStore(settings.artifact_bucket)
    knowledge = DynamoKnowledgeRepository(settings.table_name)
    registry = ExpansionRegistry(DynamoExpansionRepository(settings.table_name), artifacts)
    lifecycle = attach_review_lifecycle(
        knowledge, artifacts, registry, DynamoChangeRepository(settings.table_name)
    )
    return settings, ReferenceRepairs(artifacts, knowledge), lifecycle


def offline_preview(project_id: str, path: Path) -> ReferenceRepairPreview:
    raw = gzip.decompress(path.read_bytes()) if path.suffix == ".gz" else path.read_bytes()
    data = json.loads(raw)
    snapshot = KnowledgeSnapshot.model_validate(data.get("snapshot", data), context=STORED)
    if snapshot.project_id != project_id:
        raise ValueError("The snapshot belongs to a different project.")
    return preview_snapshot(snapshot)[0]


def summary(preview: ReferenceRepairPreview) -> dict[str, Any]:
    return {
        "project_id": preview.project_id,
        "base_version": preview.base_version,
        "digest": preview.digest,
        "safe": preview.safe,
        "metrics": preview.metrics,
        "edits": preview.edits,
        "definition_pairs": [preview.definition_pairs_before, preview.definition_pairs_after],
        "priority_pairs": [preview.priority_pairs_before, preview.priority_pairs_after],
        "removed_pairs": len(preview.normalization.removed_definition_pairs),
        "changed_collisions": len(preview.normalization.changed_name_collisions),
        "carried": preview.carried.model_dump(mode="json"),
        "unexpected_changes": preview.unexpected_changes,
    }


def main(argv: list[str] | None = None) -> None:
    args = parser().parse_args(argv)
    if args.command == "preview" and args.snapshot:
        preview = offline_preview(args.project_id, args.snapshot)
        output = summary(preview)
        receipt = preview.model_dump(mode="json")
    else:
        settings, repairs, lifecycle = services()
        if args.command == "preview":
            preview = repairs.preview(args.project_id)
            output = summary(preview)
            receipt = preview.model_dump(mode="json")
        elif args.command == "prepare":
            preview, candidate = repairs.prepare(
                args.project_id,
                expected_version=args.expected_version,
                expected_digest=args.expected_digest,
            )
            output = {**summary(preview), "candidate_version": candidate.version}
            receipt = {**preview.model_dump(mode="json"), "candidate_version": candidate.version}
        else:
            from ops.knowledge import published

            version = repairs.promote(args.project_id, args.version, by=args.by, reason=args.reason)
            # Run normal graph/translation follow-up even if review reconciliation
            # needs retrying; the version is already active at this point.
            published(settings)(args.project_id, version.version)
            reconciled = lifecycle.ensure_current(args.project_id)
            if reconciled["state"] != "complete":
                raise RuntimeError(
                    f"v{version.version} is active, but review reconciliation is incomplete."
                )
            output = {
                "project_id": args.project_id,
                "active_version": version.version,
                "review_reconciliation": reconciled,
            }
            receipt = output
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
