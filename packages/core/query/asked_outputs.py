"""What the question asks its answer to show, and whether the answer shows it.

A path that writes its own query (the model's SQL, the SPARQL Ontop translates) records,
before the query, each output the question and the person's replies ask for: in their
words, its form (one value; the values joined into one text, with the characters between
them; the values together as one JSON array in a cell; named values as one object in a
cell), whether the person asked for an id or code itself, and the query's output that
shows it. The record is the model's reading, kept as fields: what the code decides is
read from them, never from the question's words.

Joined text and a JSON array are two forms, never one read as the other (2026-12-10,
BIRD-Interact museum_6: a "comma-separated list" asked, one JSON array cell shown, even a
single id as ["ART36303"]): joined text is text (not JSON, not the engine's array), its
values joined by the separator asked, as the path's own query writes it (`JoinedBy`: the
SQL's array_join, a QuerySpec measure's aggregation list and separator); a JSON array is
one JSON cell, never joined text nor the engine's array (whose text loses each value's
edges). A form neither asked is `value`, a value a row, however the question says "list".

The separator is recorded as the characters between two values and whether the person
fixed them (`separator_exact`), and held so (`joins_as_asked`; the 2026-12-10 decision
after BIRD-Interact lf1/lf2). A mark named alone ("comma-separated") is recorded as
running text writes it, the mark and one space after it (', '), and held as that mark
with at most one ASCII space before it and one after: a tab or a line break is never its
spacing but another separator. Characters the person fixes (quoted, no spaces, a tab, a
line break) are held exactly, as is a separator of whitespace alone whoever recorded it;
nothing between the values is the empty separator, fixed. None named is empty and not
fixed (as a record stored before the field reads): any join holds it, and each path
writes ', ', the QuerySpec's list measure's own default. Joined text is the values as
they are with the separator between them, none quoted or escaped: text asked as CSV is
recorded by its comma, exactly, and its values joined as they are; CSV's quoting of a
value holding a comma, a quote or a line break is neither written nor checked (only the
separator is read, joined_text).

What ran is held to the record (`unshown`): an asked output no column shows, or one not
in the form asked, is sent back to the writer once, named; still not shown, the answer
says so (answer.asked_unshown) and a path with another after it passes the question on.
The steps that add columns of their own (a key's name: key_names, a code's labels:
shown_values) add one only beside a column that shows an asked thing by its code
(`labelled`): never beside an id or code asked as such, nor beside a column nothing
asked for. A key's name goes too beside one recorded so whose words say the thing and not
the key (key_names).
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field

Form = Literal["value", "joined", "list", "object"]

# The engine's types (QueryResult.types) an object is held in, joined text is, and a list
# is (one json cell). Athena says a column's type without its element's (array, map, row,
# json) and a text's with its length or none (varchar, char(3)).
_OBJECT_TYPES = ("map", "row")
_TEXT_TYPES = ("varchar", "char", "string")
_JSON = "json"

# What each output of the query a path wrote shows its values as, read off what it wrote
# (joined_text: the SQL's own expressions, a spec's measures): by its name, casefolded,
# the separator it joins them into one text by, or None for one it writes otherwise (JSON,
# an array, a value a row). An output its writing does not tell is not in it: its engine
# type and values alone are read.
type JoinedBy = Mapping[str, str | None]


class AskedOutput(BaseModel):
    asked: str = Field(
        description=(
            "질문(과 사용자가 되물음에 답한 말)이 결과에 보여 달라고 한 것 하나, 그 말 그대로"
        )
    )
    form: Form = Field(
        default="value",
        description=(
            "value: 행마다 값 하나 ('목록', list라는 말만으로는 행마다 하나씩). joined: 사용자가 "
            "값들을 이어 붙인 텍스트 하나로 한 칸에 달라고 했을 때(쉼표로 연결; comma-separated; "
            "カンマ区切り; 한 문자열로): 값과 값 사이의 문자는 separator에. list: 사용자가 값들을 "
            "배열(JSON 배열 등) 하나로 한 칸에 달라고 했을 때. object: 사용자가 이름 붙은 값들을 "
            "객체(JSON 등) 하나로 한 칸에 달라고 했을 때"
        ),
    )
    separator: str = Field(
        default="",
        description=(
            "joined일 때 값과 값 사이에 쓸 문자 그대로 (부호의 이름이 아니라 그 문자). 부호만 "
            "말했으면(쉼표로 연결; comma-separated; カンマ区切り) 글에서 쓰는 대로 부호와 그 뒤 "
            "공백 하나 (', ', '; '). 사용자가 문자를 정했으면 그 문자 그대로: 따옴표로 준 문자, "
            "공백 없이(','), 탭, 줄바꿈, 구분자 없이(비움). CSV는 그 쉼표(',')만: 값을 CSV처럼 "
            "따옴표로 감싸거나 이스케이프하지 않는다. 구분자를 말하지 않았거나 joined가 아니면 비움"
        ),
    )
    separator_exact: bool = Field(
        default=False,
        description=(
            "joined일 때 사용자가 값 사이의 문자를 정했으면 true (따옴표로 준 문자, 공백 없이, "
            "탭, 줄바꿈, 구분자 없이, CSV): 그 문자 그대로만 맞음. 부호만 말했거나 구분자를 "
            "말하지 않았으면 false: 부호 앞뒤 공백 하나까지는 같은 구분자"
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
    "앞 결과에서 남길 것도 (앞 결과의 모양 그대로) 넣습니다. 질문이 보일 것을 말하지 "
    "않았으면 비움"
)

Why = Literal["missing", "form", "keys", "separator"]


@dataclass(frozen=True)
class Unshown:
    """An asked output the result does not show as asked, and why; `by`: the separator
    the query joins it by instead of the one asked (why separator)."""

    output: AskedOutput
    why: Why
    type: str = ""
    by: str = ""


# How a mark named alone may be spaced where a query writes it: at most one ASCII space
# before it and one after (',', ', ', ' , ' for a comma). A tab or a line break is never a
# mark's spacing but a separator of its own.
_SPACE = " "


def joins_as_asked(output: AskedOutput, written: str) -> bool:
    """Whether a query joining `output`'s values by `written` joins them as asked:
    exactly by the characters asked where the person fixed them (`separator_exact`:
    quoted, no spaces, a tab, a line break, nothing between) or where they are whitespace
    alone (no mark to space); by the mark asked (`separator`, its ASCII spaces aside) with
    at most one ASCII space before it and one after where the person named the mark
    alone; by any where they named none (empty, not fixed)."""
    asked = output.separator
    mark = asked.strip(_SPACE)
    if output.separator_exact or (asked and not mark.strip()):
        return written == asked
    if not asked:
        return True
    return written.removeprefix(_SPACE).removesuffix(_SPACE) == mark


def _at(columns: Sequence[str], name: str) -> int | None:
    """The position of the output named `name`, as SQL reads a name written without quotation
    marks: its case aside, and where none is written so, the space around it. None when none or
    more than one is: " a " and "A" are two outputs."""
    alike = [i for i, c in enumerate(columns) if c.casefold() == name.casefold()]
    if name not in columns:
        wanted = name.strip().casefold()
        alike = [i for i, c in enumerate(columns) if c.strip().casefold() == wanted]
    return alike[0] if name.strip() and len(alike) == 1 else None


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


def _unjoined(
    output: AskedOutput, name: str, kind: str, held: list[str], joined: JoinedBy
) -> Why | None:
    """Why the column does not hold the values joined into one text by the separator
    asked; None when it does, or when neither its type, its values nor its query tell."""
    if kind and not kind.startswith(_TEXT_TYPES):
        return "form"  # JSON, the engine's array, a map: never text joined
    if not kind and held and all(_json_list(v) or _object(v) is not None for v in held):
        return "form"
    if name not in joined:
        return None
    by = joined[name]
    if by is None:
        return "form"  # its query writes them as JSON or an array, or a value a row
    return None if joins_as_asked(output, by) else "separator"


def _why(
    output: AskedOutput, name: str, type_: str, values: list[str], joined: JoinedBy
) -> Why | None:
    """Why the column (`name`: as its query writes it, casefolded) does not hold `output` in
    its form; None when it does, or when neither its type, its values nor its query tell (no
    rows, no type, not read)."""
    if output.form == "value":
        return None
    kind = type_.strip().lower()
    held = [v.strip() for v in values]
    if output.form == "joined":
        return _unjoined(output, name, kind, held, joined)
    if joined.get(name) is not None:
        # Its query joins the values into one text where one JSON value was asked.
        return "form"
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
    joined: JoinedBy | None = None,
) -> list[Unshown]:
    """Each asked output the result does not show as asked: no column of its name, or
    its column not in its form (by the engine's type, else by its values, and by what
    its query joins it by: `joined`, read off the query the path wrote; none given, none
    read). One left out for want of what no one gave (left_out) is said apart, not sent
    back."""
    found: list[Unshown] = []
    typed = len(types) == len(columns)
    kept_out = left_out(outputs)
    read = joined or {}
    for output in outputs:
        if output in kept_out:
            continue
        at = _at(columns, output.column)
        if at is None:
            found.append(Unshown(output, "missing"))
            continue
        type_ = types[at] if typed else ""
        values = [r[at] for r in rows if at < len(r) and r[at] is not None]
        name = columns[at].casefold()
        why = _why(output, name, type_, [str(v) for v in values], read)
        if why is not None:
            by = read.get(name) if why == "separator" else None
            found.append(Unshown(output, why, type_, by or ""))
    return found


# SPARQL asked for a form it has no value of (unwritten_forms): refused by this code.
UNWRITTEN_FORM = "sparql.unwritten_form"


def unwritten_forms(outputs: Sequence[AskedOutput]) -> list[AskedOutput]:
    """The asked outputs of a form a query that returns plain values alone cannot show:
    SPARQL 1.1 has no list or object value, and its GROUP_CONCAT joins values in no set
    order (Ontop's array_agg is written with none), never the same text twice."""
    return [o for o in outputs if o.form != "value"]


def unwritten_said(forms: Sequence[AskedOutput]) -> str:
    """Why SPARQL cannot answer a question asking for `forms` (unwritten_forms)."""
    asked = ", ".join(f"{o.asked} ({o.form})" for o in forms)
    return (
        f"[{UNWRITTEN_FORM}] SPARQL은 목록이나 객체 값을 돌려주지 않고, 이어 붙인 "
        f"텍스트의 값 순서를 정하지 못합니다: {asked}"
    )[:500]


_FORMS = {"list": "목록(JSON 배열) 하나", "object": "객체(JSON) 하나"}
# How what is sent back begins (a writer's loop tells its own send-back by it).
UNSHOWN_SAID = "질문이 보여 달라고 한 것을 결과가 물은 대로 보이지 않습니다:"


def _joined_by(separator: str) -> str:
    """A separator as the writer is told it: quoted as Python writes a string (a tab or a
    line break seen as one), or none."""
    return f"{separator!r}(으)로" if separator else "구분자 없이"


def _form_said(o: AskedOutput) -> str:
    """The form asked, as the writer is told it: joined text by the characters asked
    between its values, said exact where the person fixed them, or by none named."""
    if o.form != "joined":
        return f"{_FORMS[o.form]}(으)로"
    if not o.separator and not o.separator_exact:
        return "값들을 이어 붙인 텍스트 하나로"
    exactly = "정확히 " if o.separator_exact and o.separator else ""
    return f"값들을 {exactly}{_joined_by(o.separator)} 이어 붙인 텍스트 하나로"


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
        elif u.why == "separator":
            said = f"{_form_said(o)} 물었는데 출력 '{o.column}'은(는) {_joined_by(u.by)} 이었습니다"
        else:
            shown = f" ({u.type})" if u.type else ""
            said = f"{_form_said(o)} 물었는데 출력 '{o.column}'은(는) 그 모양이 아닙니다{shown}"
            if o.form == "joined":
                said += ". 물은 것은 JSON이나 배열이 아닌 텍스트입니다"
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


def recorded_at(
    outputs: Sequence[AskedOutput], columns: Sequence[str], index: int
) -> list[AskedOutput]:
    """The outputs recorded as shown at this column."""
    return [output for output in outputs if _at(columns, output.column) == index]


def asked_at(outputs: Sequence[AskedOutput], columns: Sequence[str]) -> list[int]:
    """The positions of the columns that show what was asked, in the order it was asked. The
    others are beside them to read them by: what tells the rows apart, what a rate is of. Empty
    where those are every column as they stand, or are not known: nothing recorded, or one of them
    (but one left out and said so: left_out) shown by no column of its name."""
    kept_out = left_out(outputs)
    found = [_at(columns, o.column) for o in outputs if o not in kept_out]
    shown = list(dict.fromkeys(at for at in found if at is not None))
    if None in found or shown == list(range(len(columns))):
        return []
    return shown


def requests_entity(outputs: Sequence[AskedOutput], columns: Sequence[str], index: int) -> bool:
    """A single unambiguous output asks for the entity shown at this column."""
    matches = recorded_at(outputs, columns, index)
    return (
        len(matches) == 1
        and bool(matches[0].asked.strip())
        and matches[0].form == "value"
        and not matches[0].identifier
    )
