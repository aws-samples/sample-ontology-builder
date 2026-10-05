"""A knowledge snapshot dumped to a file (docs/local/snapshots/*.json) for the ops
scripts: said by its own project, version and size before anything reads it, and refused
when it is not the one expected (2026-10-05: an example dump named csv-v14 was read as csv, and
every csv spec dropped out unsaid as metric.unknown)."""

import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from knoria_core.knowledge.model import KnowledgeSnapshot


def load_snapshot_file(
    path: str | Path,
    *,
    expect_project: str | None = None,
    expect_version: int | None = None,
) -> KnowledgeSnapshot:
    # The core read when called: prompt_ab's sides each run on a core of their own.
    from knoria_core.knowledge import model

    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    # As the API stores it, or as a version's record holds it ({"snapshot": ...}).
    snapshot = model.KnowledgeSnapshot.model_validate(
        raw.get("snapshot", raw), context=getattr(model, "STORED", None)
    )
    print(
        f"snapshot {path}: {snapshot.project_id} v{snapshot.version}, "
        f"{len(snapshot.tables)} tables, {len(snapshot.metrics)} metrics",
        file=sys.stderr,
    )
    if expect_project is not None and snapshot.project_id != expect_project:
        raise SystemExit(f"{path} is {snapshot.project_id}'s, not {expect_project}'s")
    if expect_version is not None and snapshot.version != expect_version:
        raise SystemExit(f"{path} is v{snapshot.version}, not v{expect_version}")
    return snapshot
