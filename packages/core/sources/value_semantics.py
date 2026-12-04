"""Keep observed values, source claims and approved meanings distinct from execution."""

from collections.abc import Mapping
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from core.sources.value_definitions import definitions

Meaning = Literal["unknown", "valid_code", "missing", "not_collected", "not_applicable"]


class ValueObservation(BaseModel):
    value: str
    count: int | None = None
    share: float | None = None
    sampled: bool = True


class ValueClaim(BaseModel):
    meaning: Meaning = "unknown"
    text: str
    method: Literal["source_parser", "user"] = "source_parser"


class ValueDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: str
    value: str
    meaning: Meaning
    basis: str
    rule_id: str = ""
    # Only these reviewed columns; newly discovered columns are never included.
    members: list[str] = Field(default_factory=list)
    evidence: str = ""


class ValueResolution(BaseModel):
    value: str
    meaning: Meaning = "unknown"
    state: Literal["unresolved", "confirmed", "conflict"] = "unresolved"
    claims: list[ValueClaim] = Field(default_factory=list)
    rule_id: str = ""
    basis: str = ""
    source_conflict: bool = False
    extraction_failed: bool = False
    # A meaning does not authorize dropping rows or substituting another identifier.
    join_policy: Literal["raw_equality"] = "raw_equality"
    row_policy: Literal["preserve", "exclude_rows", "exclude_entity"] = "preserve"
    substitute_identifier: str | None = None


def resolve_value(
    value: str,
    description: str,
    decision: ValueDecision | None = None,
    meanings: Mapping[str, Meaning] | None = None,
) -> ValueResolution:
    """A value's resolution: the source's entries assigning it, each claiming the meaning
    the interpreting model read it as (`meanings`, by value: ColumnKnowledge.
    source_value_meanings; unknown when not read), and a person's decision over them."""
    failed = False
    try:
        texts = definitions(description, value)
    except ValueError, RecursionError:
        texts, failed = (), True
    read = (meanings or {}).get(value, "unknown")
    claims = [ValueClaim(text=text, meaning=read) for text in texts]
    meanings = {claim.meaning for claim in claims if claim.meaning != "unknown"}
    conflict = len(meanings) > 1
    if decision is not None:
        claims.append(ValueClaim(meaning=decision.meaning, text=decision.evidence, method="user"))
        conflict |= bool(meanings - {decision.meaning})
        return ValueResolution(
            value=value,
            meaning=decision.meaning,
            state="conflict"
            if conflict
            else "unresolved"
            if decision.meaning == "unknown"
            else "confirmed",
            claims=claims,
            rule_id=decision.rule_id,
            source_conflict=conflict,
            extraction_failed=failed,
        )
    # A recognized natural-language label remains a claim until its scope is approved.
    return ValueResolution(
        value=value,
        state="conflict" if conflict else "unresolved",
        claims=claims,
        source_conflict=any(c.meaning in {"unknown", "valid_code"} for c in claims),
        extraction_failed=failed,
    )
