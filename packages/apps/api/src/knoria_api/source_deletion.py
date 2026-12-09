"""A connected source deleted by the project's owner: its tables taken out of the
knowledge (a version of its own), then what Knoria made of it, then its record.

Only what Knoria made is deleted: the tables and files of a CSV or file upload (the Glue
tables of its database, its imported data, its uploaded originals) and the source's own
folder of artifacts (catalogs, analyses with the values they read, its explanation
materials). A customer's catalog or database is never touched: its connection goes. A
connection Knoria made for the source (way B, connections.py) is what Knoria made too:
what its record says was made is removed (the rule it added to the DB's group, never the
group), after the source's record.
Each step can run again: a deletion stopped part way is finished by deleting again.
"""

import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from application.analysis.analysis_store import AnalysisRepository
from application.knowledge.knowledge_store import KnowledgeVersion, VersionConflict, load_snapshot
from application.projects.access import Role, require
from application.projects.csv_warehouse import CsvWarehouse
from application.projects.project_deletion import ours
from application.projects.source_removal import SourceRemoval
from application.projects.source_store import CsvConfig, Source
from application.questions.verified_examples import suspend_unread
from knoria_api.auth import CurrentPrincipal
from knoria_api.projects import Repository as ProjectRepo
from knoria_api.sources import Sources, source_or_404

log = logging.getLogger(__name__)

router = APIRouter(prefix="/projects/{project_id}/sources", tags=["sources"])


def busy(source: Source, analyses: AnalysisRepository) -> str:
    """What of the source is running, in words; empty when nothing is."""
    if source.status == "importing":
        return "이 소스의 파일을 가져오는 중입니다. 끝난 뒤 다시 시도해 주세요."
    if any(run.status == "running" for run in analyses.list(source.project_id, source.id)):
        return "이 소스를 분석하는 중입니다. 끝난 뒤 다시 시도해 주세요."
    return ""


def removal(request: Request) -> SourceRemoval:
    state: Any = request.app.state
    return SourceRemoval(state.knowledge, state.artifacts, state.published)


def suspend_cases(request: Request, version: KnowledgeVersion) -> None:
    """The confirmed cases that read a table the source's removal took out: suspended,
    their records in every language dropped (verified_examples.suspend_unread)."""
    state: Any = request.app.state
    runner = getattr(state, "question_runner", None)
    if runner is None:
        return
    try:
        suspend_unread(
            runner.verified,
            getattr(state, "case_index", None),
            load_snapshot(state.artifacts, version),
        )
    except Exception:  # a case left is no case shown: it compiles no more (holds)
        log.warning("source.cases_unsuspended", exc_info=True)


def erase_uploaded(warehouse: CsvWarehouse, source: Source) -> None:
    """A CSV or file upload's tables and files, Knoria's own: the Glue tables (of its own
    database alone), the imported data, the uploaded originals."""
    config = source.config
    if not isinstance(config, CsvConfig):
        return
    if ours(config.glue_database):
        for table in config.tables:
            warehouse.drop_table(config.glue_database, table.table_name)
    warehouse.delete_prefix(f"csv/{source.project_id}/{source.id}/")
    for upload in sorted({t.upload_id for t in config.tables if t.upload_id}):
        warehouse.delete_prefix(f"uploads/{source.project_id}/{upload}/")


@router.delete("/{source_id}", status_code=204)
def delete_source(
    project_id: str,
    source_id: str,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    sources: Sources,
) -> None:
    """The owner deletes a source: nothing of it stays in the knowledge, nothing Knoria
    made of it stays stored; the knowledge of the project's other sources and the terms
    its people defined stay as they are."""
    require(projects, project_id, principal.sub, Role.OWNER)
    source = source_or_404(sources, project_id, source_id)
    if source.kind == "warehouse_copy":
        # Its copy lives in the copies' own bucket and database: deleting only its
        # connection here would leave the customer's copied data behind.
        raise HTTPException(
            409, "복사해 온 소스는 아직 여기서 지울 수 없습니다. 관리자에게 요청해 주세요."
        )
    running = busy(source, request.app.state.analyses)
    if running:
        raise HTTPException(409, running)
    # The knowledge first: if it cannot be published, nothing is deleted.
    try:
        version = removal(request).remove(project_id, source_id)
    except VersionConflict as conflict:
        raise HTTPException(409, "지식이 방금 바뀌었습니다. 다시 시도해 주세요.") from conflict
    if version is not None:
        suspend_cases(request, version)
    if isinstance(source.config, CsvConfig):
        warehouse: CsvWarehouse | None = request.app.state.csv_warehouse
        if warehouse is None:
            raise HTTPException(503, "업로드한 파일을 지우려면 데이터 레이크 설정이 필요합니다.")
        erase_uploaded(warehouse, source)
    request.app.state.artifact_folders(f"projects/{project_id}/sources/{source_id}/")
    sources.delete(project_id, source_id)
    managed = getattr(request.app.state, "connections", None)
    if managed is not None:
        made = managed.of_source(project_id, source_id)
        if made is not None:
            # Without waiting: its record says how far removing it got.
            managed.remove(project_id, made.id, by_source=True)
