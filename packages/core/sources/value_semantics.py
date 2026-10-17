"""Keep observed values, source claims and approved meanings distinct from execution."""

import re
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


_LABELS: dict[str, Meaning] = {
    "정상": "valid_code",
    "정상코드": "valid_code",
    "normal": "valid_code",
    "valid": "valid_code",
    "validcode": "valid_code",
    "正常": "valid_code",
    "값없음": "missing",
    "결측": "missing",
    "결측값": "missing",
    "missing": "missing",
    "missingvalue": "missing",
    "null": "missing",
    "欠損": "missing",
    "미수집": "not_collected",
    "notcollected": "not_collected",
    "未収集": "not_collected",
    "해당없음": "not_applicable",
    "notapplicable": "not_applicable",
    "該当なし": "not_applicable",
}


def resolve_value(
    value: str, description: str, decision: ValueDecision | None = None
) -> ValueResolution:
    failed = False
    try:
        texts = definitions(description, value)
    except ValueError, RecursionError:
        texts, failed = (), True
    claims = [
        ValueClaim(text=text, meaning=_LABELS.get(re.sub(r"\s+", "", text).casefold(), "unknown"))
        for text in texts
    ]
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
