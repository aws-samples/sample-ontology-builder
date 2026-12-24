"""Present legacy answers using their saved evidence and visible historical knowledge."""

import logging
from collections.abc import Callable, Sequence

from application.artifacts import ArtifactStore
from application.knowledge.knowledge_store import KnowledgeRepository, find_version, load_snapshot
from application.knowledge.views import view_of
from application.projects.source_context_objects import load_revisions
from application.questions.question_store import Question, as_served
from core.knowledge.model import KnowledgeSnapshot
from core.query.firewall import EVERYTHING, DataScope
from core.query.money_display import currency_evidence, usd_columns, with_usd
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
    snapshot = view_of(artifacts, snapshot, scope)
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
    monetary: set[int] = set()
    for index, question in enumerate(shown):
        answer = question.answer
        if (
            question.withheld
            or question.cancel_requested
            or question.status != "answered"
            or answer is None
            or answer.status != "answered"
            or not answer.sql
            or answer.knowledge_version <= 0
        ):
            continue
        if "usd" not in answer.column_readings and currency_evidence(answer.evidence):
            monetary.add(index)
        if index in monetary or (
            answer.read is not None
            and answer.read.population is None
            and len(answer.read.tables) >= 2
        ):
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
            assert answer is not None
            if "usd" not in answer.column_readings and (
                dollars := usd_columns(snapshot, answer.sql, answer.columns, answer.evidence)
            ):
                readings = with_usd(answer.column_readings, len(answer.columns), dollars)
                answer = answer.model_copy(update={"column_readings": readings})
                shown[index] = as_served(question, {"answer": answer})
            if (
                answer.read is None
                or answer.read.population is not None
                or len(answer.read.tables) < 2
            ):
                continue
            population = read_population(snapshot, answer.sql, question.question)
            if population is None:
                continue
            read_ids = {table.id for table in answer.read.tables}
            if not {population.rows_from.id, population.containing_records.id} <= read_ids:
                continue
            read = answer.read.model_copy(update={"population": population})
            shown[index] = as_served(question, {"answer": answer.model_copy(update={"read": read})})
    return shown
