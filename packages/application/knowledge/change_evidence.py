"""Full proposal support; the ChangeSet row keeps only its bounded preview."""

from pydantic import BaseModel

from application.artifacts import ArtifactStore
from application.knowledge.change_store import ChangeSet
from core.outside_errors import error_code


class FullEvidence(BaseModel):
    project_id: str
    change_id: str
    by_change: dict[int, list[str]]


PREVIEW = 24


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


def store(artifacts: ArtifactStore, change: ChangeSet) -> ChangeSet:
    """Save all references before publishing a row that contains only a preview."""
    save(artifacts, change.project_id, change.id, change.evidence_by_change)
    preview = {index: refs[:PREVIEW] for index, refs in change.evidence_by_change.items()}
    return change.model_copy(
        update={
            "evidence_key": key(change.project_id, change.id),
            "evidence_by_change": preview,
            "evidence": list(dict.fromkeys(r for refs in preview.values() for r in refs))[:PREVIEW],
        }
    )


def expanded(artifacts: ArtifactStore, change: ChangeSet) -> ChangeSet:
    expected = key(change.project_id, change.id)
    if change.evidence_key and change.evidence_key != expected:
        raise ValueError("변경의 근거 경로가 맞지 않습니다.")
    try:
        full = FullEvidence.model_validate_json(artifacts.get_json(expected))
    except KeyError:
        return (
            change.model_copy(update={"evidence_complete": False})
            if change.evidence_key
            else change
        )
    except Exception as error:
        if error_code(error) in ("NoSuchKey", "404"):
            return (
                change.model_copy(update={"evidence_complete": False})
                if change.evidence_key
                else change
            )
        raise
    if (full.project_id, full.change_id) != (change.project_id, change.id):
        raise ValueError("변경의 근거 기록이 맞지 않습니다.")
    complete = set(full.by_change) == set(range(len(change.changes))) and all(
        set(refs) <= set(full.by_change.get(index, []))
        for index, refs in change.evidence_by_change.items()
    )
    return change.model_copy(
        update={
            "evidence_by_change": full.by_change,
            "evidence_complete": complete,
        }
    )
