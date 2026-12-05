"""Host-owned selection of saved independent queries; never a model prompt schema."""

import hashlib
import json

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator

from core.query.question_limit import QUESTION_CHARACTERS

EXPLICIT_PARTS = 16
# The most characters one saved query's text may have: a part of the person's question,
# asked as a question of its own, is never longer than a question may be.
PART_CHARACTERS = QUESTION_CHARACTERS


class ScopePart(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    index: StrictInt = Field(ge=0, lt=EXPLICIT_PARTS)
    question: str = Field(min_length=1, max_length=PART_CHARACTERS)


class ScopeSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: str = Field(pattern=r"^[a-f0-9]{64}$")
    parts: list[ScopePart] = Field(min_length=1, max_length=EXPLICIT_PARTS)
    max_selected: int = Field(default=EXPLICIT_PARTS, ge=1, le=EXPLICIT_PARTS)

    @model_validator(mode="after")
    def ordered(self) -> ScopeSelection:
        if [part.index for part in self.parts] != list(range(len(self.parts))):
            raise ValueError("Scope selection indices must follow the saved query order")
        return self


def scope_selection(question: str, version: int, parts: list[str]) -> ScopeSelection | None:
    """Keep the exact proposed texts. A larger proposal still needs to be narrowed."""
    if (
        not parts
        or len(parts) > EXPLICIT_PARTS
        or any(not part.strip() or len(part) > PART_CHARACTERS for part in parts)
    ):
        return None
    payload = json.dumps(
        ["query-scope-selection-1", question, version, parts],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return ScopeSelection(
        id=hashlib.sha256(payload.encode()).hexdigest(),
        parts=[ScopePart(index=index, question=text) for index, text in enumerate(parts)],
    )


def selected_parts(selection: ScopeSelection, selection_id: str, indices: list[int]) -> list[str]:
    """Resolve only offered indices, returning saved texts in their original order."""
    if selection.id != selection_id:
        raise ValueError("The offered scope selection changed")
    if (
        not indices
        or len(indices) > selection.max_selected
        or any(type(index) is not int for index in indices)
        or len(set(indices)) != len(indices)
        or any(index < 0 or index >= len(selection.parts) for index in indices)
    ):
        raise ValueError("Select only distinct offered query scopes")
    chosen = set(indices)
    return [part.question for part in selection.parts if part.index in chosen]
