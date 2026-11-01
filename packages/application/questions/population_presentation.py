"""Add immutable population facts to legacy answers, without changing their records."""

import logging
from collections.abc import Callable, Sequence

from application.artifacts import ArtifactStore
from application.knowledge.knowledge_store import KnowledgeRepository, find_version, load_snapshot
from application.projects.source_context_objects import load_revisions
from application.questions.question_store import Question, as_served
from core.knowledge.model import KnowledgeSnapshot
from core.query.firewall import EVERYTHING, DataScope, visible
from core.query.read import read_population
from core.source_context.project import runtime_view

log = logging.getLogger(__name__)


def population_snapshot(
    knowledge: KnowledgeRepository,
    artifacts: ArtifactStore,
    project: str,
    number: int,
    scope: DataScope,
) -> KnowledgeSnapshot:
    """Read only the historical knowledge and its declared source lineage.

    Pending personal terms and document definitions belong to new calculations,
    not to a stored answer's population. The caller supplies a fresh access scope.
    """
    version = find_version(knowledge, project, number)
    if version is None:
        raise LookupError(f"Knowledge version {number} is unavailable")
    snapshot = load_snapshot(artifacts, version)
    if (snapshot.project_id, snapshot.version) != (project, number):
        raise LookupError("The historical knowledge identity does not match")
    snapshot = visible(snapshot, scope)
    if snapshot.source_context:
        snapshot._source_context = runtime_view(
            snapshot, load_revisions(artifacts, snapshot), whole=scope == EVERYTHING
        )
    return snapshot


def with_population(
    questions: Sequence[Question], load: Callable[[str, int], KnowledgeSnapshot]
) -> list[Question]:
    """Load each exact historical version once, after the caller's access projection.

    Process versions one at a time so a long conversation does not retain many full
    catalogs. Missing metadata leaves the original answer intact. No query is run.
    """
    shown = list(questions)
    grouped: dict[tuple[str, int], list[int]] = {}
    for index, question in enumerate(shown):
        answer = question.answer
        if (
            question.withheld
            or question.cancel_requested
            or question.status != "answered"
            or answer is None
            or answer.status != "answered"
            or not answer.sql
            or answer.read is None
            or answer.read.population is not None
            or len(answer.read.tables) < 2
            or answer.knowledge_version <= 0
        ):
            continue
        grouped.setdefault((question.project_id, answer.knowledge_version), []).append(index)
    for (project, version), indices in grouped.items():
        try:
            snapshot = load(project, version)
        except Exception as error:
            log.warning(
                "question.population_unavailable project=%s version=%s error=%s",
                project,
                version,
                type(error).__name__,
            )
            continue
        if (snapshot.project_id, snapshot.version) != (project, version):
            continue
        for index in indices:
            question = shown[index]
            answer = question.answer
            assert answer is not None and answer.read is not None
            population = read_population(snapshot, answer.sql, question.question)
            if population is None:
                continue
            read_ids = {table.id for table in answer.read.tables}
            if not {population.rows_from.id, population.containing_records.id} <= read_ids:
                continue
            read = answer.read.model_copy(update={"population": population})
            shown[index] = as_served(question, {"answer": answer.model_copy(update={"read": read})})
    return shown
