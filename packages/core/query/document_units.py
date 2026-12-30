"""The unit a document says its data is kept in, and the one that figures of it are given in, read
once with the document.

"The till file is kept in cents" and "reports are in dollars" are of every number made of those
columns: what came in, the average sale, the highest. A calculation read from the document's own
words divides by a hundred where it has to. A figure of no definition, a published metric or a
column added up, was given as it is kept: a sum a hundred times what it is, or not, by whether
whoever wrote the question's spec thought of it, right in one language and wrong in another, of
one question (2026-12-30). Nothing of it is the question's to decide.

It is read in two steps, for most documents say nothing of a unit. The document's model is given
its statements alone and names those that speak of one (`find`). Only where some say in which unit
data is kept is it given them with the project's columns of numbers (`read`), and says of each
such statement which columns those are, which statement says in what unit figures of them are
given, and what turns the one into the other. Where no statement says that, the unit it is kept
in is all that is held: that the document writes its own prices in another is no word of how a
figure is given.

What the model writes, code holds (`_held`): each clause stands in its statement, the columns are
columns of numbers of the catalog, and what turns a value is a whole number, as one unit is a
number of the other by its own meaning. A rate of the day, or what a litre of something weighs, is
none. What does not hold is told back once. Two readings then have to say one thing of a column,
and where they part a third says which of them it is with.

A question's figures are then turned by code (core.query.kept_units).
"""

import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime
from itertools import combinations
from typing import Any, Literal, NamedTuple

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from core.documents.model import DocumentStatement
from core.knowledge.json_columns import with_field_columns
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.knowledge.sql import is_number
from core.prompts import text
from core.query.context import converse_within
from core.query.document_names import letters
from core.query.document_repeats import Fault, _misquoted
from core.query.document_uncounted import request_text
from core.query.tooluse import decoded
from core.untrusted import BLOCK

PROMPT_VERSION = "documents-units-1"
FOUND = "record_unit_statements"
TOOL = "record_units"
FOUND_TOKENS = 2_000
ANSWER_TOKENS = 6_000
# The statements one call is given to find those that speak of a unit among, and the calls of one
# document at most: a longer one has its first ones read.
FOUND_AT_ONCE = 250
MOST_FOUND = 12
# The statements of a unit one document is asked of at most.
MOST_STATEMENTS = 40
# How often a document is read, all at once; and once more where the two part on a column, which
# is then what two of the three say of it.
READINGS = 2
# How often a reading is told what of it does not hold.
TOLD = 1
# The largest number one unit is taken to be of another.
MOST_BY = 10**12

type Column = tuple[str, str]
type Turn = Literal["/", "*"]


class Names(BaseModel):
    """What readers call a unit, by their language."""

    model_config = ConfigDict(extra="forbid")

    en: str
    ko: str
    ja: str


class UnitSaid(BaseModel):
    model_config = ConfigDict(extra="forbid")

    n: int = Field(description="the number of the statement that says so")
    quote: str = Field(description="the clause that says so, copied exactly from it")
    names: Names


class GivenSaid(UnitSaid):
    op: Turn = Field(description="/ or *: what turns a value as it is kept into one as it is given")
    by: float = Field(description="the whole number it is divided or multiplied by")


class ColumnsSaid(BaseModel):
    """The columns kept in one unit."""

    model_config = ConfigDict(extra="forbid")

    columns: list[str] = Field(description="each column as database.table.column")
    kept: UnitSaid
    given: GivenSaid | None = None


class Answer(BaseModel):
    units: list[ColumnsSaid] = []


class Found(BaseModel):
    """The statements that speak of a unit, by their numbers."""

    kept: list[int] = Field(
        default=[], description="those that say in which unit data is kept, by their numbers"
    )
    given: list[int] = Field(
        default=[],
        description="those that say in which unit amounts are given to readers, by their numbers",
    )


class Unit(BaseModel):
    """A unit as one statement of a document says it."""

    statement: str
    quote: str
    names: dict[str, str]


class KeptUnit(BaseModel):
    """The columns of a table that a document says are kept in one unit, and the one figures of
    them are given in, where it says so: `op` and `by` turn a value as it is kept into it."""

    table: str
    columns: list[str]
    kept: Unit
    given: Unit | None = Field(default=None, exclude_if=lambda v: v is None)
    op: Turn = "/"
    by: int = 1

    @property
    def statements(self) -> list[str]:
        said = [self.kept, *([self.given] if self.given is not None else [])]
        return list(dict.fromkeys(one.statement for one in said))

    @property
    def turned(self) -> bool:
        """Whether figures of them are given in another unit than they are kept in."""
        return self.given is not None and self.by != 1


class DocumentUnits(BaseModel):
    """What the statements of a document's analysis say of units, kept beside it."""

    project_id: str
    document_id: str
    analysis_version: int
    model: str
    prompt_version: str = PROMPT_VERSION
    created_at: datetime
    # The statements that speak of a unit data is kept in and of one figures are given in, and
    # what the statements were when they were found.
    says_kept: list[str] = []
    says_given: list[str] = []
    said: str = ""
    kept: list[KeptUnit] = []
    # The columns no two readings said one thing of, and why; what did not hold of an answer.
    apart: dict[str, str] = Field(default={}, exclude_if=lambda v: not v)
    lost: list[str] = Field(default=[], exclude_if=lambda v: not v)
    # What the statements and the columns of numbers were as they were read: "" where what they
    # say is still to be read.
    basis: str = ""


class ColumnRead(NamedTuple):
    """What one reading says of a column."""

    kept: Unit
    given: Unit | None
    op: Turn
    by: int


class Read(NamedTuple):
    """What the readings of a document's statements say together (DocumentUnits)."""

    kept: list[KeptUnit]
    apart: dict[str, str]
    lost: list[str]


type Converse = Callable[[list[dict[str, Any]]], dict[str, Any] | None]


# ---- which statements speak of a unit --------------------------------------------------------


def parts_of(statements: Sequence[DocumentStatement]) -> list[list[int]]:
    """The places of the statements each call is given, in their order."""
    places = list(range(len(statements)))[: FOUND_AT_ONCE * MOST_FOUND]
    return [places[i : i + FOUND_AT_ONCE] for i in range(0, len(places), FOUND_AT_ONCE)]


def _asking(
    client: Any, model_id: str, system: Sequence[str], tool: str, about: str, tokens: int
) -> Callable[[type[BaseModel]], Converse]:
    def of(answer: type[BaseModel]) -> Converse:
        schema = answer.model_json_schema()
        schema.pop("title", None)
        spec = {"toolSpec": {"name": tool, "description": about, "inputSchema": {"json": schema}}}
        first, *rest = system
        given = [{"text": first}, BLOCK, *({"text": more} for more in rest)]

        def ask(messages: list[dict[str, Any]]) -> dict[str, Any] | None:
            response = converse_within(
                client,
                "definitions",
                modelId=model_id,
                system=[*given, {"cachePoint": {"type": "default"}}],
                messages=messages,
                toolConfig={"tools": [spec], "toolChoice": {"tool": {"name": tool}}},
                inferenceConfig={"maxTokens": tokens},
            )
            blocks = response["output"]["message"]["content"]
            return next((b["toolUse"]["input"] for b in blocks if "toolUse" in b), None)

        return ask

    return of


def finding(client: Any, model_id: str) -> Converse:
    """Asks the model of the document which of its statements speak of a unit."""
    about = "Record which statements speak of the unit that an amount or a measure is in."
    system = [text("documents/units/find")]
    return _asking(client, model_id, system, FOUND, about, FOUND_TOKENS)(Found)


def find(
    statements: Sequence[DocumentStatement],
    sections: Mapping[int, str],
    places: Sequence[int],
    ask: Converse,
) -> tuple[list[int], list[int]] | None:
    """The places of the statements among `places` that say in which unit data is kept, and of
    those that say in which one amounts are given; None where the answer is none of its form."""
    said = [
        {"n": i + 1, "under": sections.get(s.evidence.segment, "").strip(), "says": s.text}
        for i, s in ((i, statements[i]) for i in places)
    ]
    shown = json.dumps({"statements": said}, ensure_ascii=False)
    wrote = ask([{"role": "user", "content": [{"text": shown}]}])
    try:
        found = Found.model_validate(decoded(wrote or {}, overclosed=True))
    except ValidationError:
        return None
    asked = {i + 1 for i in places}
    kept, given = (
        sorted({n - 1 for n in each if n in asked}) for each in (found.kept, found.given)
    )
    return kept, given


# ---- which columns, and what turns them --------------------------------------------------------


def _amount(column: ColumnKnowledge) -> bool:
    """Whether a column may hold an amount or a measure: a number that is no key, code or time."""
    named = column.role in ("identifier", "time", "code") or column.partition_key
    return is_number(column.type) and not named


def _name(table: TableKnowledge) -> str:
    return f"{table.database}.{table.name}"


def amounts(view: KnowledgeSnapshot) -> dict[str, Column]:
    """The columns of numbers by the names they are written by."""
    return {
        f"{_name(t)}.{c.name}".casefold(): (t.id, c.name)
        for t in view.tables
        for c in t.columns
        if _amount(c)
    }


def amounts_text(snapshot: KnowledgeSnapshot) -> str:
    """The project's columns of numbers as the model reads them, "" for one of none."""
    shown = []
    for table in with_field_columns(snapshot).tables:
        columns = [
            {
                "column": c.name,
                "type": c.type,
                **({"label": c.label} if c.label else {}),
                **({"unit": c.unit} if c.unit else {}),
                **({"says": says} if (says := c.source_description or c.description) else {}),
            }
            for c in table.columns
            if _amount(c)
        ]
        if columns:
            about = {"label": table.label, "says": table.description, "grain": table.grain}
            named = {k: v for k, v in about.items() if v}
            shown.append({"table": _name(table), **named, "columns": columns})
    return json.dumps(shown, ensure_ascii=False) if shown else ""


def asking(client: Any, model_id: str, shown: str) -> Converse:
    """Asks the model of the document, `shown`: the columns of numbers as it reads them."""
    about = "Record which columns the document says are kept in a unit, and how they are given."
    system = [text("documents/units/system"), f"AMOUNTS\n{shown}"]
    return _asking(client, model_id, system, TOOL, about, ANSWER_TOKENS)(Answer)


def read(
    statements: Sequence[DocumentStatement],
    sections: Mapping[int, str],
    places: Sequence[int],
    snapshot: KnowledgeSnapshot,
    ask: Converse,
    *,
    at_once: Callable[[Callable[[int], Any], Iterable[int]], Iterable[Any]] = map,
    begin: Callable[[], bool] = lambda: True,
    failed: Callable[[Exception], None] = lambda _: None,
) -> Read | None:
    """What the statements at `places` say of the units of the project's columns (module doc);
    None where a call did not answer. `at_once`: runs the readings (a pool's map), None for one it
    did not wait for; `begin`: whether a call may begin now; `failed`: told of one that did not
    answer."""
    known, shown = amounts(with_field_columns(snapshot)), request_text(statements, sections, places)
    lost: list[str] = []

    def one(_: int) -> dict[Column, ColumnRead] | None:
        if not begin():
            return None
        try:
            return _once(ask, known, statements, places, shown, begin, lost)
        except Exception as error:
            failed(error)
            return None

    readings = [found for found in at_once(one, range(READINGS)) if found is not None]
    if len(readings) < READINGS:
        return None
    columns = list(dict.fromkeys(c for found in readings for c in found))
    if any(_together([found.get(c) for found in readings]) is None for c in columns):
        third = [found for found in at_once(one, [READINGS]) if found is not None]
        columns = list(dict.fromkeys([*columns, *(c for found in third for c in found)]))
        readings += third
    apart: dict[str, str] = {}
    said: dict[Column, ColumnRead] = {}
    for column in columns:
        together = _together([found.get(column) for found in readings])
        if together is None:
            apart[".".join(column)] = _parted([found.get(column) for found in readings])
        elif isinstance(together, ColumnRead):
            said[column] = together
    return Read(_grouped(said), apart, list(dict.fromkeys(lost)))


def _alike(a: ColumnRead, b: ColumnRead) -> bool:
    if a.given is None or b.given is None:
        named = letters(a.kept.names["en"]) == letters(b.kept.names["en"])
        return a.given is b.given and (named or a.kept.statement == b.kept.statement)
    return (a.op, a.by) == (b.op, b.by) or a.by == b.by == 1


def _together(said: Sequence[ColumnRead | None]) -> ColumnRead | bool | None:
    """What two readings of a column say as one: the first two that do, False where two say
    nothing of it, None where no two do."""
    for a, b in combinations(said, 2):
        if a is None or b is None:
            if a is b:
                return False
        elif _alike(a, b):
            return a
    return None


def _parted(said: Sequence[ColumnRead | None]) -> str:
    told = [x for x in said if x is not None]
    if len(told) < 2:
        return "columns_apart"
    return "given_apart" if len({x.given is None for x in told}) > 1 else "turn_apart"


def _grouped(said: Mapping[Column, ColumnRead]) -> list[KeptUnit]:
    """The columns of each table that the same words say one thing of, together."""
    found: dict[tuple[Any, ...], KeptUnit] = {}
    for (table, column), one in said.items():
        given = one.given.statement if one.given is not None else ""
        key = (table, one.kept.statement, given, one.op, one.by)
        if (of := found.get(key)) is not None:
            of.columns.append(column)
        else:
            turn: dict[str, Any] = {"op": one.op, "by": one.by} if one.given is not None else {}
            found[key] = KeptUnit(
                table=table, columns=[column], kept=one.kept, given=one.given, **turn
            )
    return list(found.values())


# ---- one reading -------------------------------------------------------------------------------


def _once(
    ask: Converse,
    known: Mapping[str, Column],
    statements: Sequence[DocumentStatement],
    places: Sequence[int],
    shown: str,
    begin: Callable[[], bool],
    lost: list[str],
) -> dict[Column, ColumnRead]:
    """One reading: what does not hold is told back, while there is time, and read once more."""
    messages: list[dict[str, Any]] = [{"role": "user", "content": [{"text": shown}]}]
    found: dict[Column, ColumnRead] = {}
    for turn in range(TOLD + 1):
        wrote = ask(messages) or {}
        faults: list[Fault] = []
        for entry in _answers(wrote, faults):
            now = _held(known, statements, places, entry)
            if isinstance(now, Fault):
                faults.append(now)
                continue
            for column, one in now.items():
                if (before := found.get(column)) is not None and not _alike(before, one):
                    faults.append(
                        Fault("said_twice", f"{column[1]} is recorded in two units: it is in one")
                    )
                else:
                    found[column] = one
        lost += [x.code for x in faults]
        if not faults or turn == TOLD or not begin():
            break
        messages += _sent_back(wrote, faults, turn + 1)
    return found


def _answers(wrote: Mapping[str, Any], faults: list[Fault]) -> list[ColumnsSaid]:
    """The entries answered, each that is of its form: one that is not fails no other."""
    units = decoded(dict(wrote), overclosed=True).get("units")
    said = []
    for each in units if isinstance(units, list) else []:
        try:
            said.append(ColumnsSaid.model_validate(each))
        except ValidationError as error:
            first = error.errors()[0]
            at = ".".join(map(str, first["loc"]))
            faults.append(Fault("not_of_its_form", f"an entry's {at}: {first['msg']}"))
    return said


def _sent_back(wrote: Mapping[str, Any], faults: Sequence[Fault], n: int) -> list[dict[str, Any]]:
    told = "Of this answer some does not hold:\n" + "\n".join(f"- {x.said}" for x in faults)
    told += (
        "\nWrite record_units again, whole. What the words or `AMOUNTS` do not tell is left out; "
        "nothing is filled in to make it hold."
    )
    call = {"toolUseId": f"{TOOL}_sent_back_{n}", "name": TOOL, "input": dict(wrote)}
    result = {"toolUseId": call["toolUseId"], "content": [{"text": told}], "status": "error"}
    return [
        {"role": "assistant", "content": [{"toolUse": call}]},
        {"role": "user", "content": [{"toolResult": result}]},
    ]


def _held(
    known: Mapping[str, Column],
    statements: Sequence[DocumentStatement],
    places: Sequence[int],
    said: ColumnsSaid,
) -> dict[Column, ColumnRead] | Fault:
    """What is held of one entry, or what of it does not hold."""
    if not said.columns:
        return Fault("no_columns", "an entry names the columns that are kept in its unit")
    if unknown := [c for c in said.columns if c.casefold() not in known]:
        return Fault("unknown_column", f"`AMOUNTS` has no {', '.join(unknown[:5])}")
    units = []
    for one in (said.kept, said.given):
        if one is None:
            units.append(None)
            continue
        if one.n - 1 not in places:
            return Fault("unknown_statement", f"no statement has the number {one.n}")
        rule = statements[one.n - 1]
        if (fault := _misquoted(rule, {"quote": one.quote})) is not None:
            return fault
        names = {k: v.strip() for k, v in one.names.model_dump().items()}
        if not all(names.values()):
            return Fault("unnamed", f"the unit of the statement {one.n} is named in each language")
        units.append(Unit(statement=rule.id, quote=one.quote.strip(), names=names))
    kept, given = units
    assert kept is not None
    op, by = (said.given.op, said.given.by) if said.given is not None else ("/", 1.0)
    if not (1 <= by <= MOST_BY and float(by).is_integer()):
        return Fault(
            "no_whole_number",
            f"`by` is a whole number, and {by:g} is none: turn it the other way (`*` for `/`), or "
            "leave `given` null where one unit is no whole number of the other",
        )
    one_of = ColumnRead(kept, given, op, int(by))
    return {known[c.casefold()]: one_of for c in said.columns}
