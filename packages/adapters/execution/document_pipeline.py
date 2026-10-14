"""A document's analysis on Step Functions, its graph loaded and its pages' lines found by
our Lambda functions (application.documents.document_pipeline)."""

from adapters.execution import lambdas
from application.documents.document_pipeline import GraphLoader, OcrFn
from core.documents.model import Box


def lambda_ocr(function_name: str) -> OcrFn | None:
    if not function_name:
        return None

    def detect(key: str) -> list[tuple[Box, str]]:
        body = lambdas.call(function_name, {"key": key})
        return [
            (
                Box(**dict(zip(("left", "top", "width", "height"), line["box"], strict=True))),
                line["text"],
            )
            for line in body["lines"]
        ]

    return detect


def lambda_graph_loader(function_name: str) -> GraphLoader | None:
    if not function_name:
        return None

    def load(
        project_id: str, document_id: str, key: str | None, version: int | None = None
    ) -> None:
        body = {
            "project_id": project_id,
            "document_id": document_id,
            "key": key,
            "version": version,
        }
        if key is None:
            lambdas.start(function_name, body)
            return
        result = lambdas.call(function_name, body, read_timeout=300)
        if not result.get("loaded"):
            raise RuntimeError("Document graph publication was not confirmed")

    return load
