"""Bounded, CAS-fenced headers; full immutable records live under evaluations."""

import json
from collections.abc import Callable
from contextlib import suppress
from typing import Any
from uuid import uuid4

from application.artifacts import ArtifactStore
from application.knowledge.expansion_store import ExpansionConflict, ExpansionRepository
from core.query.execution_trace import fingerprint

PREFIX = "EVAL_IMPROVEMENT:"


class ImprovementStore:
    def __init__(
        self,
        rows: ExpansionRepository,
        artifacts: ArtifactStore,
        open_project: Callable[[str], bool] = lambda _project: True,
        erase: Callable[[str], object] | None = None,
    ) -> None:
        self.rows, self.artifacts = rows, artifacts
        self.open_project, self.erase = open_project, erase or artifacts.delete

    def get(self, project: str, key: str) -> tuple[int, dict[str, Any]] | None:
        row = self.rows.get(project, PREFIX + key)
        if row is None:
            return None
        ref = row.data["artifact"]
        if not ref.startswith(f"projects/{project}/evaluations/improvements/"):
            raise ValueError("개선 기록의 프로젝트가 맞지 않습니다.")
        body = json.loads(self.artifacts.get_json(ref))
        if fingerprint(body) != row.data["digest"]:
            raise ValueError("개선 기록의 지문이 맞지 않습니다.")
        return row.revision, body

    def put(
        self,
        project: str,
        key: str,
        value: dict[str, Any],
        revision: int | None,
        *,
        guards: dict[str, int | None] | None = None,
    ) -> int:
        value = dict(value)
        previous = self.rows.get(project, PREFIX + key)
        if previous is not None and previous.revision == revision:
            value["_previous"] = {
                "artifact": previous.data["artifact"],
                "digest": previous.data["digest"],
                "revision": previous.revision,
            }
        digest = fingerprint(value)
        ref = f"projects/{project}/evaluations/improvements/{uuid4().hex}/{digest}.json"
        expected = {PREFIX + key: revision}
        expected.update({PREFIX + k: v for k, v in (guards or {}).items()})
        header = {
            "artifact": ref,
            "digest": digest,
            "state": value.get("state"),
            "run_id": value.get("origin_run_id", value.get("run_id")),
            "title": str(value.get("title", ""))[:240],
        }
        puts = {PREFIX + key: header}
        if key.startswith(("EXPOSED:", "REFERENCE:")):
            # Fence publication against exposure or source identity changes arriving
            # after its final review.
            marker = PREFIX + "EXPOSURE_REVISION"
            current = self.rows.get(project, marker)
            expected[marker] = current.revision if current else None
            puts[marker] = {"state": "exposure-recorded"}
        try:
            if not self.open_project(project):
                raise ExpansionConflict("프로젝트가 삭제되었습니다.")
            self.artifacts.put_json(ref, json.dumps(value, ensure_ascii=False))
            if not self.open_project(project):
                raise ExpansionConflict("프로젝트가 삭제되었습니다.")
            self.rows.transact(project, expected, puts)
        except BaseException:
            with suppress(Exception):
                self.erase(ref)
            raise
        return (revision or 0) + 1

    def history(self, project: str, key: str) -> list[dict[str, Any]]:
        current = self.require(project, key)[1]
        found = []
        for _ in range(20):
            found.append(current)
            previous = current.get("_previous")
            if not previous:
                break
            ref = previous["artifact"]
            if not ref.startswith(f"projects/{project}/evaluations/improvements/"):
                raise ValueError("이력의 프로젝트가 맞지 않습니다.")
            current = json.loads(self.artifacts.get_json(ref))
            if fingerprint(current) != previous["digest"]:
                raise ValueError("이력 지문이 맞지 않습니다.")
        return found

    def page(self, project: str, prefix: str, after: str = "") -> tuple[list, str | None]:
        rows, cursor = self.rows.page(project, PREFIX + prefix, 20, PREFIX + after if after else "")
        return [
            {"key": r.key.removeprefix(PREFIX), "revision": r.revision, **r.data} for r in rows
        ], cursor.removeprefix(PREFIX) if cursor else None

    def require(self, project: str, key: str, revision: int | None = None) -> tuple[int, dict]:
        found = self.get(project, key)
        if found is None or (revision is not None and found[0] != revision):
            raise ExpansionConflict("개선 기록이 변경되었습니다. 다시 읽어 주세요.")
        return found
