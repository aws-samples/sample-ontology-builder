"""Full proposal support; the ChangeSet row keeps only its bounded preview."""

from pydantic import BaseModel

from application.artifacts import ArtifactStore
from application.knowledge.change_store import ChangeSet
from core.outside_errors import error_code


class FullEvidence(BaseModel):
    project_id: str
    change_id: str
    by_change: dict[int, list[str]]


def key(project: str, change: str) -> str:
    return f"projects/{project}/knowledge/change-evidence/{change}.json"


def save(artifacts: ArtifactStore, project: str, change: str, refs: dict[int, list[str]]) -> None:
    artifacts.put_json(
        key(project, change),
        FullEvidence(
            project_id=project,
            change_id=change,
            by_change=refs,
        ).model_dump_json(),
    )


def expanded(artifacts: ArtifactStore, change: ChangeSet) -> ChangeSet:
    try:
        full = FullEvidence.model_validate_json(
            artifacts.get_json(key(change.project_id, change.id))
        )
    except KeyError:
        return change
    except Exception as error:
        if error_code(error) in ("NoSuchKey", "404"):
            return change
        raise
    if (full.project_id, full.change_id) != (change.project_id, change.id):
        raise ValueError("변경의 근거 기록이 맞지 않습니다.")
    return change.model_copy(update={"evidence_by_change": full.by_change})
