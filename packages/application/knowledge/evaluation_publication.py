"""Add reviewed input guards to the existing knowledge publication CAS."""

from typing import Any

from application.knowledge.knowledge_store import KnowledgeRepository, KnowledgeVersion


class EvaluationPublication:
    def __init__(
        self, knowledge: KnowledgeRepository, registry: dict[str, int], evaluations: dict[str, int]
    ) -> None:
        self.knowledge, self.registry, self.evaluations = knowledge, registry, evaluations

    def __getattr__(self, key: str) -> Any:
        return getattr(self.knowledge, key)

    def activate(self, version: KnowledgeVersion, replaces: int | None) -> None:
        version = version.model_copy(
            update={
                "registry_guards": version.registry_guards | self.registry,
                "evaluation_guards": version.evaluation_guards | self.evaluations,
            }
        )
        self.knowledge.activate(version, replaces)
