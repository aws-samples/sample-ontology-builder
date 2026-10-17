"""Bounded, resumable transition; old snapshots, case IDs and decisions are never rewritten."""

import argparse
import json
from pathlib import Path

from application.knowledge.registration_transition import transition_cases
from knoria_api.app import create_app


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=30)
    parser.add_argument("--case-after", default="")
    parser.add_argument("--document-after", default="")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--resume", type=Path)
    args = parser.parse_args()
    if not 1 <= args.limit <= 100:
        parser.error("--limit must be between 1 and 100")
    state = create_app().state
    before = state.knowledge.active(args.project)
    prior = json.loads(args.resume.read_text()) if args.resume else None
    if prior and (prior["project"] != args.project or prior["execute"] != args.execute):
        parser.error("Resume must use the same project and execution mode")
    case_complete = bool(prior and prior.get("cases_complete"))
    if prior:
        args.case_after = prior["cases"]["next"] or args.case_after
        args.document_after = prior.get("document_next") or args.document_after
    case_report = (
        {"items": [], "next": None}
        if case_complete
        else transition_cases(
            state.expansion_registry,
            args.project,
            after=args.case_after,
            limit=args.limit,
            execute=args.execute,
            source_store=state.source_knowledge,
        )
    )
    case_complete = case_report["next"] is None
    # Finish case classification first: ambiguous legacy rejections must block
    # registration before any old document can enter the automatic graph.
    documents = []
    following = None if prior and prior.get("complete") else args.document_after
    if case_complete and not (prior and prior.get("complete")):
        available = sorted(state.document_reads.list(args.project), key=lambda item: item.id)
        selected = [
            document
            for document in available
            if document.id > args.document_after and document.analysis_version is not None
        ]
        for document in selected[: args.limit]:
            row = {
                "document_id": document.id,
                "analysis_version": document.analysis_version,
                "action": "index_source_knowledge",
            }
            if args.execute:
                try:
                    result = state.source_knowledge.reindex(document)
                    row.update(
                        nodes=result.get("nodes", 0),
                        edges=result.get("edges", 0),
                        issues=result.get("issues", []),
                    )
                except Exception as error:
                    row.update(action="quality_unavailable", error=type(error).__name__)
            documents.append(row)
        following = selected[args.limit - 1].id if len(selected) > args.limit else None
    after = state.knowledge.active(args.project)
    if (before.version if before else None) != (after.version if after else None):
        raise RuntimeError(
            "Canonical knowledge changed during transition; compare against the new version"
        )
    report = {
        "project": args.project,
        "execute": args.execute,
        "canonical_version_unchanged": before.version if before else None,
        "cases": case_report,
        "cases_complete": case_complete,
        "documents": documents,
        "document_next": following,
        "complete": case_complete and following is None,
        "note": "No approval or rejection was synthesized. SQL snapshots were not published.",
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(
        json.dumps(
            {
                "cases": len(case_report["items"]),
                "documents": len(documents),
                "case_next": case_report["next"],
                "document_next": following,
                "canonical_version": report["canonical_version_unchanged"],
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
