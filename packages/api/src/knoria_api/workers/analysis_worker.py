"""Worker Lambda. `action` selects a stage of analysis or CSV import, or answers a question."""

from functools import cache
from typing import Any

from knoria_api.analysis import Pipeline
from knoria_api.analysis_store import DynamoAnalysisRepository
from knoria_api.artifacts import S3ArtifactStore
from knoria_api.csv_import import CsvImportPipeline, DynamoUploadRepository
from knoria_api.csv_warehouse import AwsCsvWarehouse
from knoria_api.knowledge_store import DynamoKnowledgeRepository
from knoria_api.question_store import DynamoQuestionRepository
from knoria_api.questions import QuestionRunner
from knoria_api.settings import get_settings
from knoria_api.source_store import DynamoSourceRepository
from knoria_core.analysis.athena import AthenaTarget


@cache
def _analysis() -> Pipeline:
    settings = get_settings()
    return Pipeline(
        runs=DynamoAnalysisRepository(settings.table_name),
        sources=DynamoSourceRepository(settings.table_name),
        artifacts=S3ArtifactStore(settings.artifact_bucket),
        knowledge=DynamoKnowledgeRepository(settings.table_name),
    )


@cache
def _csv_import() -> CsvImportPipeline:
    settings = get_settings()
    return CsvImportPipeline(
        sources=DynamoSourceRepository(settings.table_name),
        uploads=DynamoUploadRepository(settings.table_name),
        warehouse=AwsCsvWarehouse(
            settings.datalake_bucket,
            AthenaTarget(
                workgroup=settings.csv_workgroup, output_location=settings.csv_query_output
            ),
        ),
        artifacts=S3ArtifactStore(settings.artifact_bucket),
        runs=DynamoAnalysisRepository(settings.table_name),
        budget_bytes=settings.analysis_budget_bytes,
    )


@cache
def _questions() -> QuestionRunner:
    settings = get_settings()
    return QuestionRunner(
        questions=DynamoQuestionRepository(settings.table_name),
        knowledge=DynamoKnowledgeRepository(settings.table_name),
        artifacts=S3ArtifactStore(settings.artifact_bucket),
        sources=DynamoSourceRepository(settings.table_name),
        model_id=settings.llm_model_id,
    )


ACTIONS = {
    "prepare": lambda: _analysis().prepare,
    "profile": lambda: _analysis().profile,
    "link": lambda: _analysis().link,
    "interpret": lambda: _analysis().interpret,
    "publish": lambda: _analysis().publish,
    "finalize": lambda: _analysis().finalize,
    "fail": lambda: _analysis().fail,
    "csv_prepare": lambda: _csv_import().prepare,
    "csv_import_table": lambda: _csv_import().import_table,
    "csv_finalize": lambda: _csv_import().finalize,
    "csv_fail": lambda: _csv_import().fail,
    "ask": lambda: _questions().run,
}


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    action = event.pop("action", None)
    if action not in ACTIONS:
        raise ValueError(f"unknown action: {action!r}")
    return ACTIONS[action]()(event)
