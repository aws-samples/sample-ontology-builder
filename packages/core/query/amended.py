"""A reading sent back says what changes in it, and the rest stands as it was written.

A spec sent back with a word about one part of it (intent._sent_back) was written again whole, and
the writing is most of what that reading takes: of 324 turns of eight businesses 149 readings were
written again, 12 s each, 18% of all the time their models took, and in half of them a period, a
condition or a term was all that differed (2026-12-31). So its writer is told that the call is an
edit laid over the one shown above it (`how`), which is shown without the fields that say nothing
(`as_called`), and what it leaves out is read from there (`laid_over`). Asked so, 22 of those
readings came back in 6.5 s for 10.0. All that reads a spec after that reads the whole of it.

Why a call does not answer is that call's own, never kept: what it asks back, what it refuses for,
the parts it takes the question apart in. One that answers has none, and one that does not says so
each time, or a question its writer found settled would be asked. Its reason is kept while both
answer or neither does. A period in days and one by its kind are one thing said two ways: the one
written stands. A reading that was no spec at all has nothing to stand on, and is written whole.
"""

import logging
from collections.abc import Mapping
from typing import Any

from core.prompts import text
from core.query.plan.held import collapsed
from core.query.spec import QuerySpec
from core.query.spec_edit import SpecEdit
from core.query.whole_list import as_written

log = logging.getLogger(__name__)

# How an error's writer is told; one shown its question back or a rule (second_look.LookAgain) is by
# prompts/query/intent/only-changes.md.
_HOW = (
    "\n\n고쳐 쓰는 방법: 이번 호출은 위의 spec에 덮어쓰는 수정입니다. 바뀌는 필드만 적습니다. "
    "적지 않은 필드는 위의 값이 그대로 쓰이므로 같은 값을 다시 적지 마세요. 기간만 고친다면 "
    '{"answerable": true, "period": {…}}가 전부입니다. 목록 필드를 고치면 그 목록은 전체를 '
    "적고, 비우려면 null이나 []를 적습니다."
)
# Of a call that did not answer: why it did not is no field that stays.
_WHY_AGAIN = " answerable=false로 두면 그 까닭(clarify, lacks 등)은 그대로여도 다시 적습니다."
_ASKS_AGAIN = (
    " Where it still does not answer, write why (`clarify`, `lacks`) again, changed or not."
)
# Of an edit of the answer before the question: what is kept is this call's, never that answer's.
_OF_THIS_KO = (
    " 그대로 쓰이는 것은 바로 위 호출의 값이고, previous_answer에만 있는 것은 적어야 담깁니다."
)
_OF_THIS = (
    " What stays is that of the call above; what only previous_answer holds is in it once you "
    "write it."
)
# What a call says of itself alone: why it does not answer.
_UNANSWERED = ("clarify", "chat", "unsupported", "refused_for", "lacks", "parts")
# The one thing two fields say, each in its own way.
_PERIOD = ("period", "period_relative")
# What an asked output names by its label.
_LABELLED = ("measures", "dimensions")
_FIELDS = QuerySpec.model_fields.keys() | SpecEdit.model_fields.keys()
_LISTS = frozenset(name for name, field in QuerySpec.model_fields.items() if field.default == [])


def as_called(spec: QuerySpec, edit: SpecEdit | None = None) -> dict[str, Any]:
    """The call a spec was, as its writer made it: a held definition by the reference it was
    written as, no field that says nothing, and its record of the answer it edits (`edit`)."""
    call = as_written(collapsed(spec)).model_dump(mode="json", exclude_defaults=True)
    if edit is not None and edit.edits_previous:
        call |= edit.model_dump(mode="json", exclude_defaults=True)
    return call


def how(call: Mapping[str, Any], *, looked: bool = False) -> str:
    """What the writer of `call` is told of writing it again (`looked`: shown it a second time, no
    error of it). Of an edit of the answer before, whose value a field it leaves out keeps."""
    again, edits = call.get("answerable") is not True, bool(call.get("edits_previous"))
    if looked:
        said = text("query/intent/only-changes")
        return f"\n\n{said}{_OF_THIS if edits else ''}{_ASKS_AGAIN if again else ''}"
    return f"{_HOW}{_OF_THIS_KO if edits else ''}{_WHY_AGAIN if again else ''}"


def laid_over(before: Mapping[str, Any], again: dict[str, Any]) -> dict[str, Any]:
    """The call `again`, an edit of the one before it, whole: what it leaves out as it was. As it
    is where it holds no field of a spec, or takes the question apart: it is no edit of one."""
    if not again.keys() & _FIELDS or again.get("parts"):
        return again
    now = {name: [] if value == "" and name in _LISTS else value for name, value in again.items()}
    answered = before.get("answerable") is True
    answers = now.setdefault("answerable", answered) is True
    left = {*_UNANSWERED, *(["reason"] if answers is not answered else [])}
    if any(now.get(name) for name in _PERIOD):
        left.update(_PERIOD)
    stands = {name: value for name, value in before.items() if name not in left | now.keys()}
    inner = stands.get("over")
    if isinstance(inner, dict) and any(now.get(name) for name in _PERIOD):
        # Those of an inner query are the question's too: a period written anew is in their place.
        stands["over"] = {name: value for name, value in inner.items() if name != "period"}
    log.info("intent.amended wrote=%d kept=%d", len(again), len(stands))
    return _by_their_labels(before, stands | now)


def _labels(call: Mapping[str, Any], name: str) -> list[str]:
    parts = call.get(name)
    return [p.get("label", "") if isinstance(p, dict) else "" for p in parts or []]


def _by_their_labels(before: Mapping[str, Any], call: dict[str, Any]) -> dict[str, Any]:
    """`call` with each asked output by the label its column has in it. An edit writes one and not
    the other: the outputs again with the label told from memory ("rate" for its "rate (%)"), or
    the figures by other labels. Named by no column, an output is one the spec does not show."""
    outputs = call.get("outputs")
    if not isinstance(outputs, list) or not all(isinstance(o, dict) for o in outputs):
        return call
    shown = {label for name in _LABELLED for label in _labels(call, name) if label}
    was = {o.get("asked"): o.get("column") for o in before.get("outputs") or []}
    renamed: dict[str, str] = {}
    for name in _LABELLED:
        old, new = _labels(before, name), _labels(call, name)
        if len(old) == len(new):
            renamed |= dict(zip(old, new, strict=True))

    def named(output: dict[str, Any]) -> dict[str, Any]:
        column = output.get("column")
        if not column or column in shown:
            return output
        for other in (was.get(output.get("asked")), renamed.get(column)):
            if other in shown:
                return output | {"column": other}
        return output

    return call | {"outputs": [named(o) for o in outputs]}
