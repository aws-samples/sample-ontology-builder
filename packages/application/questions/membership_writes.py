"""Admission for new membership operations and their durable representations.

Disabling writes preserves readable historical answers. A metadata update may keep
exactly the membership specs and provenance already present in that same record;
it cannot introduce a different operation. Repository revision checks still decide
whether that record is the version being updated.
"""

from dataclasses import dataclass

from core.query.answer import Answer, PlanCrash
from core.query.engines import Authored, SpecEngine, SpecRequest
from core.query.membership_intent import protected
from core.query.read import Read, ReadMembership
from core.query.spec import QuerySpec


class MembershipWritesDisabled(RuntimeError):
    def __init__(self) -> None:
        super().__init__("New membership operations are disabled")


def admit_spec(spec: QuerySpec | None, *, enabled: bool) -> None:
    if not enabled and spec is not None and protected(spec):
        raise MembershipWritesDisabled


def representations(value: object) -> dict[tuple[str, ...], str]:
    """Only typed executable specs/provenance, not a customer's similarly named data."""
    from application.questions.question_store import CalculationPreview, Question

    found: dict[tuple[str, ...], str] = {}

    def visit(item: object, path: tuple[str, ...]) -> None:
        if isinstance(item, QuerySpec) and protected(item):
            found[path] = "spec:" + item.model_dump_json()
            return
        if isinstance(item, ReadMembership):
            found[path] = "read:" + item.model_dump_json()
            return
        fields: tuple[str, ...] = ()
        if isinstance(item, Question):
            # calculation_preview is a served projection, not part of stored_json.
            fields = ("answer", "pending_calculation")
        elif isinstance(item, CalculationPreview):
            fields = ("answer",)
        elif isinstance(item, Answer):
            fields = ("spec", "read", "plan_crash")
        elif isinstance(item, PlanCrash):
            fields = ("spec",)
        elif isinstance(item, Read):
            fields = ("membership",)
        for field in fields:
            visit(getattr(item, field), (*path, field))

    visit(value, ())
    return found


def _cleared_result(question: object) -> bool:
    if getattr(question, "status", None) not in {"cancelled", "failed"}:
        return False
    answer = getattr(question, "answer", None)
    return answer is None or (
        getattr(answer, "status", None) in {"cancelled", "failed"}
        and not any(getattr(answer, name, None) for name in ("sql", "rows", "spec", "read"))
    )


def admit_write(value: object, previous: object | None = None) -> None:
    """Called only while writes are disabled, before any durable side effect."""
    new, old = representations(value), representations(previous)
    if any(old.get(path) != body for path, body in new.items()):
        raise MembershipWritesDisabled
    for path in old.keys() - new.keys():
        # Cancellation/lease cleanup drops a private preview, or discards the whole
        # result using the existing cancelled/failed contract. Removing just the
        # membership from an otherwise usable spec/read is never a metadata update.
        if (
            path[:1] == ("pending_calculation",)
            and getattr(value, "pending_calculation", None) is None
        ):
            continue
        if path[:1] == ("answer",) and _cleared_result(value):
            continue
        raise MembershipWritesDisabled


@dataclass(frozen=True)
class _ReadOnlyEngine:
    engine: SpecEngine

    @property
    def name(self) -> str:
        return self.engine.name

    def author(self, request: SpecRequest) -> Authored:
        if self.name == "llm_membership":
            raise MembershipWritesDisabled
        authored = self.engine.author(request)
        admit_spec(authored.spec, enabled=False)
        return authored


def writer(engine: SpecEngine, *, enabled: bool) -> SpecEngine:
    """The guard also applies to an explicit ReplayEngine or another injected writer."""
    return engine if enabled else _ReadOnlyEngine(engine)
