"""What the question asks its answer to show, and whether the answer shows it.

A path that writes its own query (the model's SQL, the SPARQL Ontop translates) records,
before the query, each output the question and the person's replies ask for: in their
words, its form (one value; the values together as one list in a cell; named values as
one object in a cell), whether the person asked for an id or code itself, and the
query's output that shows it. The record is the model's reading, kept as fields: what
the code decides is read from them, never from the question's words.

What ran is held to the record (`unshown`): an asked output no column shows, or one not
in the form asked (a list asked, a string of joined values shown), is sent back to the
writer once, named; still not shown, the answer says so (answer.asked_unshown) and a path
with another after it passes the question on. The steps that add columns of their own (a
key's name: key_names, a code's labels: shown_values) add one only beside a column that
shows an asked thing by its code (`labelled`): never beside an id or code asked as such,
nor beside a column nothing asked for.
"""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field

Form = Literal["value", "list", "object"]

# The engine's types (QueryResult.types) an object is held in; a list is one json cell.
# Athena says a column's type without its element's (array, map, row, json).
_OBJECT_TYPES = ("map", "row")
_JSON = "json"


class AskedOutput(BaseModel):
    asked: str = Field(
        description=(
            "질문(과 사용자가 되물음에 답한 말)이 결과에 보여 달라고 한 것 하나, 그 말 그대로"
        )
    )
    form: Form = Field(
        default="value",
        description=(
            "value: 행마다 값 하나. list: 사용자가 값들을 배열·목록 하나로 한 칸에 달라고 "
            "했을 때. object: 사용자가 이름 붙은 값들을 객체(JSON 등) 하나로 한 칸에 달라고 했을 때"
        ),
    )
    keys: list[str] = Field(
        default=[],
        description="object일 때 사용자가 말한 키 이름들, 말한 그대로. 말하지 않았으면 비움",
    )
    identifier: bool = Field(
        default=False,
        description=(
            "사용자가 그것의 id나 코드 값 자체를 보여 달라고 했으면 true. 대상(국가, 상품 등)을 "
            "물었으면 false"
        ),
    )
    column: str = Field(
        default="",
        description=(
            "그것을 보이는 쿼리 출력의 이름 그대로(SQL은 AS 별칭, SPARQL은 ? 없는 변수 이름). "
            "보이지 못하면 비우고 reason에 이유"
        ),
    )
    needs: str = Field(
        default="",
        description=(
            "column을 비운 까닭이, 그것을 계산하는 데 필요한 것(값마다의 수, 계산식, 기준값)을 "
            "이 대화에서 이미 되물었는데도 질문·사용자의 답·문서·정의 어디에서도 받지 못해서일 "
            "때만: 무엇이 필요한지 한 줄, 질문의 언어로. 아직 묻지 않았으면 되묻고 비움"
        ),
    )


OUTPUTS_FIELD = (
    "질문이 결과에 보여 달라고 한 것마다 하나씩, 물은 순서로, 쿼리를 쓰기 전에 적습니다. "
    "질문의 말에 사용자가 준 뜻(terms)이 더 달라고 한 것도, 앞 결과를 이어 묻는 질문이면 "
    "앞 결과에서 남길 것도 넣습니다. 질문이 보일 것을 말하지 않았으면 비움"
)

Why = Literal["missing", "form", "keys"]


@dataclass(frozen=True)
class Unshown:
    """An asked output the result does not show as asked, and why."""

    output: AskedOutput
    why: Why
    type: str = ""


def _at(columns: Sequence[str], name: str) -> int | None:
    """The position of the output named `name` (as SQL reads an unquoted name: its case
    aside), None when none or more than one is."""
    wanted = name.strip().casefold()
    found = [i for i, c in enumerate(columns) if c.casefold() == wanted]
    return found[0] if wanted and len(found) == 1 else None


def _object(value: str) -> dict[str, object] | None:
    try:
        read = json.loads(value)
    except ValueError:
        return None
    return read if isinstance(read, dict) else None


def _json_list(value: str) -> bool:
    try:
        return isinstance(json.loads(value), list)
    except ValueError:
        return False


def _why(output: AskedOutput, type_: str, values: list[str]) -> Why | None:
    """Why the column does not hold `output` in its form; None when it does, or when
    neither its type nor its values tell (no rows, no type)."""
    if output.form == "value":
        return None
    kind = type_.strip().lower()
    held = [v.strip() for v in values]
    if output.form == "list":
        # One JSON array: an engine's array comes back as its values' text between
        # brackets, unquoted ("[jkennedy, timothyjoyce]"), and a value holding a comma is
        # no longer told from two (2026-12-09, BIRD-Interact vaccine_6 and virtual_9).
        if kind and not kind.startswith(_JSON):
            return "form"
        return None if all(_json_list(v) for v in held) else "form"
    if kind.startswith(_OBJECT_TYPES):
        return None
    if kind and not kind.startswith(_JSON):
        return "form"
    if not all(v.startswith("{") for v in held):
        return "form"
    if output.keys:
        objects = [_object(v) for v in held]
        if any(o is not None and not set(output.keys) <= set(o) for o in objects):
            return "keys"
    return None


def left_out(outputs: Sequence[AskedOutput]) -> list[AskedOutput]:
    """The asked outputs the writer left out for want of what no one gave (`needs`, no
    column): the answer shows the rest and names each of these with what it needs, never
    shown as if complete, and no other path is asked for it (it would need the same)."""
    return [o for o in outputs if o.needs.strip() and not o.column.strip()]


def unshown(
    outputs: Sequence[AskedOutput],
    columns: Sequence[str],
    types: Sequence[str] = (),
    rows: Sequence[Sequence[str | None]] = (),
) -> list[Unshown]:
    """Each asked output the result does not show as asked: no column of its name, or
    its column not in its form (by the engine's type, else by its values). One left out
    for want of what no one gave (left_out) is said apart, not sent back."""
    found: list[Unshown] = []
    typed = len(types) == len(columns)
    kept_out = left_out(outputs)
    for output in outputs:
        if output in kept_out:
            continue
        at = _at(columns, output.column)
        if at is None:
            found.append(Unshown(output, "missing"))
            continue
        type_ = types[at] if typed else ""
        values = [r[at] for r in rows if at < len(r) and r[at] is not None]
        why = _why(output, type_, [str(v) for v in values])
        if why is not None:
            found.append(Unshown(output, why, type_))
    return found


def unwritten_forms(outputs: Sequence[AskedOutput]) -> list[AskedOutput]:
    """The asked outputs of a form a query that returns plain values alone cannot show
    (SPARQL 1.1 has no list or object value)."""
    return [o for o in outputs if o.form != "value"]


_FORMS = {"list": "목록(JSON 배열) 하나", "object": "객체(JSON) 하나"}
# How what is sent back begins (a writer's loop tells its own send-back by it).
UNSHOWN_SAID = "질문이 보여 달라고 한 것을 결과가 물은 대로 보이지 않습니다:"


def sent_back(missed: Sequence[Unshown]) -> str:
    """What the writer is told of the outputs its result does not show as asked."""
    lines = []
    for u in missed:
        o = u.output
        if u.why == "missing":
            said = (
                f"출력 '{o.column}'이(가) 결과에 없습니다"
                if o.column.strip()
                else "보이는 출력이 없습니다"
            )
        elif u.why == "keys":
            said = f"출력 '{o.column}'의 객체에 키 {', '.join(o.keys)}이(가) 모두 있지 않습니다"
        else:
            shown = f" ({u.type})" if u.type else ""
            said = (
                f"{_FORMS[o.form]}(으)로 물었는데 출력 '{o.column}'은(는) 그 모양이 아닙니다{shown}"
            )
        lines.append(f"- {o.asked}: {said}")
    return (
        UNSHOWN_SAID
        + "\n"
        + "\n".join(lines)
        + "\n각각을 물은 모양의 출력 하나로 보이고, outputs의 column에 그 출력 이름을 적으세요."
    )


def said(missed: Sequence[Unshown]) -> list[str]:
    """The asked outputs not shown, in the person's words (the answer's note names them)."""
    return list(dict.fromkeys(u.output.asked for u in missed))


def labelled(outputs: Sequence[AskedOutput], columns: Sequence[str]) -> set[int] | None:
    """The positions a step may add a name or a label beside: each column showing an
    asked thing (not an id or code asked as such). None when nothing was recorded: every
    position, as before the record."""
    if not outputs:
        return None
    return {at for o in outputs if not o.identifier and (at := _at(columns, o.column)) is not None}
