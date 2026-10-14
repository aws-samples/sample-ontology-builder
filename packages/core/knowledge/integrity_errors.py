from core.knowledge.edit import EditError


class KnowledgeIntegrityError(EditError):
    """An invalid proposed asset, with a stable cause and the affected records."""

    def __init__(self, code: str, target: str, message: str, related: list[str]) -> None:
        super().__init__(message)
        self.detail = {
            "code": code,
            "target": target,
            "message": message,
            "related": related,
        }
