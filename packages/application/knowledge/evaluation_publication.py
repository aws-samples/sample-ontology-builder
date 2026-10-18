"""Add reviewed input guards to the existing knowledge publication CAS."""

from typing import Any

from application.knowledge.knowledge_store import KnowledgeRepository, KnowledgeVersion


class EvaluationPublication:
    def __init__(
        self,
        knowledge: KnowledgeRepository,
        registry: dict[str, int],
        evaluations: dict[str, int],
        documents: dict[str, str] | None = None,
        rejections: list[tuple[str, str]] | None = None,
    ) -> None:
        self.knowledge, self.registry, self.evaluations = knowledge, registry, evaluations
        self.documents, self.rejections = documents or {}, rejections or []

    def __getattr__(self, key: str) -> Any:
        return getattr(self.knowledge, key)

    def activate(self, version: KnowledgeVersion, replaces: int | None) -> None:
        version = version.model_copy(
            update={
                "registry_guards": version.registry_guards | self.registry,
                "evaluation_guards": version.evaluation_guards | self.evaluations,
                "document_guards": version.document_guards | self.documents,
                "rejection_guards": [*version.rejection_guards, *self.rejections],
            }
        )
        self.knowledge.activate(version, replaces)
