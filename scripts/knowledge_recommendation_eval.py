"""Offline retrieval evaluation on explicit labels; makes no model or production calls."""

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from application.artifacts import InMemoryArtifactStore
from application.knowledge.expansion_models import Candidate
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import InMemoryExpansionRepository
from application.knowledge.expansion_suggestions import CandidateIndex, LabelledPair, evaluate
from core.knowledge.edit import TermAdd
from core.knowledge.model import TermKnowledge


def run(dataset: dict[str, Any]) -> dict[str, Any]:
    registry = ExpansionRegistry(InMemoryExpansionRepository(), InMemoryArtifactStore())
    candidates: dict[str, Candidate] = {}
    descriptions: dict[str, str] = {}
    labels = []
    for pair in dataset["pairs"]:
        ids = []
        for side in ("left", "right"):
            value = pair[side]
            candidate = registry.observe(
                "synthetic",
                TermAdd(
                    term=TermKnowledge(
                        term=value["term"],
                        meaning=value["meaning"],
                        source="person:synthetic",
                        added_by="synthetic",
                        added_at=datetime(2026, 10, 1, tzinfo=UTC),
                    )
                ),
                source_kind="person",
                source_id=pair["id"],
                content_version="1",
                locator=side,
                extractor="labelled-example",
                run_id="1",
                knowledge_version=0,
                scope=value.get("scope", {}),
            )
            candidates[candidate.id] = candidate
            descriptions[candidate.id] = value["term"] + " " + value["meaning"]
            ids.append(candidate.id)
        labels.append(LabelledPair(ids[0], ids[1], pair["expected"], pair["reason"]))
    index = CandidateIndex(list(candidates.values()), lambda item: descriptions[item.id])
    report: dict[str, Any] = evaluate(index, labels, limit=len(candidates))
    # UUIDs are runtime identities. Reports use stable example IDs for reproducible diffs.
    by_pair = {
        (label.left, label.right): pair["id"]
        for label, pair in zip(labels, dataset["pairs"], strict=True)
    }
    report["failures"] = [
        {
            "example": by_pair[(failure["left"], failure["right"])],
            **{key: value for key, value in failure.items() if key not in {"left", "right"}},
        }
        for failure in report["failures"]
    ]
    from core.knowledge.proposal_identity import fingerprint

    report["dataset"] = fingerprint(dataset)
    report.update(
        synthetic=bool(dataset.get("synthetic")),
        semantic_model=None,
        limitation="Retrieval baseline only; no production accuracy claim.",
    )
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    report = (
        json.dumps(run(json.loads(args.dataset.read_text())), ensure_ascii=False, indent=2) + "\n"
    )
    if args.out:
        args.out.write_text(report)
    else:
        print(report, end="")


if __name__ == "__main__":
    main()
