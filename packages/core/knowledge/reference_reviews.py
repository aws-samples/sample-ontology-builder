"""Review receipts for an ambiguous reference, separate from identity scope grants."""

import hashlib
import json
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator


def digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


class ReferenceReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    concept: str = Field(min_length=1)
    table: str = Field(min_length=1)
    source_id: str = Field(min_length=1)
    columns: list[str] = Field(min_length=1)
    basis: str = Field(pattern=r"^[0-9a-f]{64}$")
    outcome: Literal["unlinked", "linked"]
    scope: str = ""
    by: str = Field(min_length=1, max_length=200)
    reason: str = Field(min_length=1, max_length=4000)
    at: AwareDatetime
    revision: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def meaningful(self):
        if not self.by.strip() or not self.reason.strip():
            raise ValueError("A reference decision requires its reviewer and reason")
        if len(set(self.columns)) != len(self.columns) or any(not c for c in self.columns):
            raise ValueError("Reference columns must be nonempty and distinct")
        if (self.outcome == "unlinked" and self.scope) or (
            self.outcome == "linked" and not self.scope
        ):
            raise ValueError("Only a linked decision has a target scope")
        return self

    @property
    def key(self) -> str:
        return digest([self.concept, self.source_id, self.table, sorted(self.columns)])


class ReferenceChoice(BaseModel):
    table: str
    columns: list[str]
    reference_columns: list[str]
    scope: str
    join: str
    key_types: list[str]


class ReferenceCase(BaseModel):
    concept: str
    table: str
    source_id: str
    columns: list[str]
    choices: list[ReferenceChoice]

    @property
    def key(self) -> str:
        return digest([self.concept, self.source_id, self.table, sorted(self.columns)])

    @property
    def basis(self) -> str:
        # Join names and coverage scores may change without changing the identity
        # question. Only eligible targets, key order, types and scopes decide it.
        options = {json.dumps(c.model_dump(exclude={"join"}), sort_keys=True) for c in self.choices}
        return digest([self.key, sorted(options)])

    def accepts(self, review: ReferenceReview) -> bool:
        if review.key != self.key or review.basis != self.basis:
            return False
        if review.outcome == "unlinked":
            return not review.scope
        return any(
            choice.scope == review.scope and choice.reference_columns == review.columns
            for choice in self.choices
        )
