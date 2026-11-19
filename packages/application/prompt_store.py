"""Where the prompt screen keeps what it writes (core/prompts): stored sets and the set
applied. DynamoDB and S3 hold them deployed (adapters/persistence/prompt_sets); this
module's in-memory store stands in for a local process and the tests."""

from datetime import UTC, datetime
from typing import Any, Protocol

from core import prompts


class Conflict(Exception):
    """Another application was made since the one the person saw."""


class PromptStore(Protocol):
    def store(self, texts: dict[str, str]) -> str: ...

    def active(self) -> dict[str, Any]: ...

    def apply(self, set_id: str, base: str, by: str, revision: int) -> dict[str, Any]: ...

    def applied(self, limit: int = 20) -> list[dict[str, Any]]: ...


class InMemoryPromptStore:
    def __init__(self) -> None:
        self.sets: dict[str, bytes] = {}
        self._active: dict[str, Any] = {}
        self._applied: list[dict[str, Any]] = []

    def store(self, texts: dict[str, str]) -> str:
        found = prompts.set_id(texts)
        self.sets.setdefault(found, prompts.encoded(texts))
        return found

    def read(self, set_id: str) -> bytes:
        return self.sets[set_id]

    def activation(self) -> prompts.Activation | None:
        if not self._active:
            return None
        return prompts.Activation(set_id=self._active["set_id"], base=self._active["base"])

    def active(self) -> dict[str, Any]:
        return dict(self._active)

    def apply(self, set_id: str, base: str, by: str, revision: int) -> dict[str, Any]:
        if int(self._active.get("revision", 0)) != revision:
            raise Conflict
        item = {
            "set_id": set_id,
            "base": base,
            "by": by,
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
            "previous": self._active.get("set_id", ""),
            "revision": revision + 1,
        }
        self._active = item
        self._applied.insert(0, item)
        prompts.forget_activation()
        return item

    def applied(self, limit: int = 20) -> list[dict[str, Any]]:
        return self._applied[:limit]
