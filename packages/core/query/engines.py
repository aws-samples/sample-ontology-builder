"""Who writes the QuerySpec: a spec engine.

The QuerySpec path is one compiler over one spec type; what varies is how the spec is
authored from the question. An engine gets the question with everything known about
it (the knowledge, the conversation so far, the user's answers to what was asked
back, and why its previous spec did not hold) and returns a spec, or raises
IntentError. The compiler, the firewall and the review read every engine's spec the
same way, so an engine never writes SQL.

Engines are registered by name; a deployment chooses one (KNORIA_SPEC_ENGINE).
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Protocol

from core.knowledge.model import KnowledgeSnapshot
from core.query.intent import SpecFailure, fitted_catalog, square_root_for, written
from core.query.knowledge_use import given as knowledge_given
from core.query.period_order import newest_grain
from core.query.requested_service import candidate_catalog
from core.query.second_look import Given
from core.query.spec import QuerySpec
from core.query.spec_edit import SpecEdit


@dataclass(frozen=True)
class SpecRequest:
    question: str
    snapshot: KnowledgeSnapshot
    today: date
    # Earlier turns of the conversation: {"question", "summary"}.
    history: list[dict[str, str]] | None = None
    # The user's answers to what was asked back about this question's words.
    answered: list[dict[str, str]] | None = None
    # This engine's previous spec for the question (None: its answer was not a spec) and
    # why it did not hold: it did not compile or run, came back empty, or was doubted.
    failed: SpecFailure | None = None
    # Service/table choices the person already made, oldest first.
    chosen: tuple[str, ...] = ()
    # What the writer of `failed` recorded of the answer it edits: its call is shown with it.
    failed_edit: SpecEdit | None = None


@dataclass(frozen=True)
class Authored:
    spec: QuerySpec
    tokens: dict[str, int]
    # What was cut from the catalog the spec was written over (trim.py): none, whole.
    trimmed: tuple[str, ...] = ()
    # Written over the question's tables alone (linking.py).
    linked: bool = False
    # A spec written before, given again (ReplayEngine): its days were read when it was
    # written, and are not asked of it again.
    replayed: bool = False
    # One that was never answered: it asked back, and is answered now (ReplayEngine.resumed).
    resumed: bool = False
    # A follow-up's record of how it edits the spec shown before it (spec_edit.SpecEdit):
    # none when there was none, or the engine writes no record.
    edit: SpecEdit | None = None
    # What the question was read by, the writer's rules aside (second_look.Given).
    given: Given = field(default_factory=Given)


class SpecEngine(Protocol):
    @property
    def name(self) -> str: ...

    def author(self, request: SpecRequest) -> Authored:
        """The spec for `request.question`. Raises IntentError, whose retry keeps the
        original input separate from its validation diagnostic."""
        ...


@dataclass(frozen=True)
class ModelSpecEngine:
    """The model fills the QuerySpec through a forced tool call over the knowledge
    catalog (intent.py)."""

    client: Any
    model_id: str
    name: str = "llm"
    membership: bool = False

    def author(self, request: SpecRequest) -> Authored:
        candidates = candidate_catalog(request.snapshot, request.question, request.chosen)
        fitted = fitted_catalog(
            candidates,
            membership=self.membership,
            square_root=square_root_for(candidates, request.question, request.answered),
            period_order=bool(newest_grain(request.question)),
        )
        knowledge_given("queryspec", fitted)
        spec, tokens, edit, given = written(
            request.question,
            candidates,
            self.client,
            self.model_id,
            request.today,
            history=request.history,
            failed=request.failed,
            answered=request.answered,
            fitted=fitted,
            chosen=request.chosen,
            failed_edit=request.failed_edit,
            **({"membership": True} if self.membership else {}),
        )
        return Authored(spec, tokens, fitted.dropped, fitted.linked, edit=edit, given=given)


@dataclass(frozen=True)
class ReplayEngine:
    """A spec written before (kept in an evaluation report), given again as it was: the
    compiler of this release over it, no model. `resumed`: the one that asked back which
    relationship is meant, read by the one picked: its first answer, not one shown before."""

    spec: QuerySpec
    name: str = "replay"
    resumed: bool = False

    def author(self, request: SpecRequest) -> Authored:
        return Authored(self.spec, {}, replayed=True, resumed=self.resumed)


# name -> engine, made with the model the deployment uses.
ENGINES: dict[str, Callable[[Any, str], SpecEngine]] = {
    "llm": lambda client, model_id: ModelSpecEngine(client, model_id),
    "llm_membership": lambda client, model_id: ModelSpecEngine(
        client, model_id, name="llm_membership", membership=True
    ),
}
DEFAULT_ENGINE = "llm"


def spec_engine(name: str, *, client: Any, model_id: str) -> SpecEngine:
    try:
        make = ENGINES[name]
    except KeyError:
        known = ", ".join(sorted(ENGINES))
        raise ValueError(f"unknown spec engine {name!r}; known: {known}") from None
    return make(client, model_id)
