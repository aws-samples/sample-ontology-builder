"""Explicit intent checks around membership authoring, outside the pure compiler."""

import re
from collections.abc import Iterator

from pydantic import BaseModel

from core.query.spec import Condition, Dimension, Membership, QuerySpec

HISTORICAL = "membership.event_time"
INVALID = "membership.invalid"
UNSUPPORTED = "membership.unsupported"
_PAST_MEMBERSHIP = re.compile(
    r"(?:당시|그때|발생\s*시점|거래\s*시점|대여\s*시점|사건\s*시점)"
    r"(?:의|\s)*(?:소속|분류|담당자?|배정|카테고리)"
    r"|(?:소속|분류|담당자?|배정|카테고리)(?:을|를|는|은|\s)*"
    r"(?:당시|그때|발생\s*시점|거래\s*시점|대여\s*시점)(?:\s*기준)?"
    r"|(?:membership|assignment|classification|category|categories)"
    r"\s+(?:at\s+(?:the\s+)?(?:time|date)\s+of|as\s+of\s+the\s+event)"
    r"|(?:historical|event[- ]time)\s+(?:membership|assignment|classification|categor)"
    r"|(?:当時|その時|発生時|取引時|貸出時)(?:の|\s)*(?:所属|分類|担当|割当|カテゴリ)"
    r"|(?:所属|分類|担当|割当|カテゴリ)(?:を|は|\s)*(?:当時|その時|発生時|取引時)",
    re.I,
)
_CURRENT_MEMBERSHIP = re.compile(
    r"(?:현재|지금)(?:의|\s)*(?:소속|분류|담당|배정|카테고리)"
    r"|(?:current|present[- ]day)\s+(?:membership|assignment|classification|categor)"
    r"|(?:現在|今)(?:の|\s)*(?:所属|分類|担当|割当|カテゴリ)",
    re.I,
)
_PAST_UNSPECIFIED = re.compile(r"당시|그때|当時|その時|\bat that time\b", re.I)


def _models(value: object) -> Iterator[BaseModel]:
    if isinstance(value, BaseModel):
        yield value
        for name in type(value).model_fields:
            yield from _models(getattr(value, name))
    elif isinstance(value, list | tuple):
        for item in value:
            yield from _models(item)


def present(spec: QuerySpec) -> bool:
    return any(
        isinstance(value, Dimension) and value.membership is not None for value in _models(spec)
    )


def raw_marker(value: object) -> str | None:
    """Preserve a known refusal marker even when a model mistakenly writes a list."""
    if value in (HISTORICAL, INVALID, UNSUPPORTED):
        return str(value)
    if isinstance(value, list):
        markers = {raw_marker(item) for item in value}
        return next(
            (marker for marker in (HISTORICAL, UNSUPPORTED, INVALID) if marker in markers), None
        )
    return None


def declared(value: object) -> bool:
    """Retain a raw operation even if another field prevents parsing its spec."""
    if isinstance(value, dict):
        return (
            value.get("membership") is not None
            or raw_marker(value.get("unsupported")) is not None
            or any(declared(v) for v in value.values())
        )
    if isinstance(value, list):
        return any(declared(item) for item in value)
    return False


def historical(spec: QuerySpec) -> bool:
    return spec.unsupported == HISTORICAL or any(
        isinstance(value, Membership) and value.time_basis == "event_time"
        for value in _models(spec)
    )


def protected(spec: QuerySpec) -> bool:
    return present(spec) or refused(spec)


def refused(spec: QuerySpec) -> bool:
    """An explicit unsupported operation must not become chat or another SQL path."""
    return historical(spec) or spec.unsupported in (INVALID, UNSUPPORTED)


def failed_authoring(question: str, code: str, *, membership_writer: bool) -> QuerySpec | None:
    """A failed parse cannot erase an explicit membership request before fallback."""
    if not membership_writer:
        return None
    if code == HISTORICAL:
        return QuerySpec(answerable=False, unsupported=HISTORICAL)
    refused = requested_time(question, QuerySpec(answerable=False), membership_writer=True)
    if historical(refused):
        return refused
    return QuerySpec(answerable=False, unsupported=code) if code in (INVALID, UNSUPPORTED) else None


def _without_quoted_values(question: str, spec: QuerySpec) -> str:
    """A quoted filter value is data, not an instruction about membership time."""
    for condition in (value for value in _models(spec) if isinstance(value, Condition)):
        values = condition.value if isinstance(condition.value, list) else [condition.value]
        for value in values:
            if not isinstance(value, str) or not value:
                continue
            for left, right in (
                ("'", "'"),
                ('"', '"'),
                ("`", "`"),
                ("“", "”"),
                ("\u2018", "\u2019"),
                ("「", "」"),
            ):
                quoted = left + value + right
                question = question.replace(quoted, " " * len(quoted))
    return question


def requested_time(question: str, spec: QuerySpec, *, membership_writer: bool = False) -> QuerySpec:
    """Keep a historical request explicit so it is refused, never answered as current.

    Direct historical-membership phrases take precedence. An isolated past cue is
    ambiguous for an authored membership unless current membership is explicit.
    An ordinary fact period does not itself declare a membership operation.
    """
    has_membership = present(spec)
    if not has_membership and not membership_writer:
        return spec
    words = _without_quoted_values(question, spec)
    historical = bool(_PAST_MEMBERSHIP.search(words)) or bool(
        has_membership and _PAST_UNSPECIFIED.search(words) and not _CURRENT_MEMBERSHIP.search(words)
    )
    if not historical:
        return spec
    if not has_membership:
        # Even a malformed interpretation must not fall through into current
        # classification. Only the opt-in membership writer adds this declaration.
        return spec.model_copy(
            update={
                "answerable": False,
                "unsupported": HISTORICAL,
            }
        )

    def replace_time(value: BaseModel) -> BaseModel:
        if isinstance(value, Membership):
            return value.model_copy(update={"time_basis": "event_time"})
        updates: dict[str, object] = {}
        for name in type(value).model_fields:
            child = getattr(value, name)
            if isinstance(child, BaseModel):
                updates[name] = replace_time(child)
            elif isinstance(child, list):
                updates[name] = [
                    replace_time(item) if isinstance(item, BaseModel) else item for item in child
                ]
        return value.model_copy(update=updates)

    changed = replace_time(spec)
    assert isinstance(changed, QuerySpec)
    return changed
