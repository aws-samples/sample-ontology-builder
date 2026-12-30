"""The rows a document says are in no figure of the business, read once with it.

"A ticket printed for a rehearsal is in none of our figures" is of every number made of tickets.
It was given to each question as the words of a rule, and whoever wrote the question's spec decided
again whether the rule touched it, and by which column: right in one language and wrong in
another, of one question. Nothing of it is the question's to decide. Which rows those are is said
by the document and told by the catalog, once.

A rule that leaves rows out of all its document defines was found as such with the document (core.
documents.bearings: `counts`, of everything). The calculations of what the document defines were
read with it, and each holds its condition among its own (ReadCalculation.in_it). Here the
document's model is asked of the rule alone: whether it leaves those rows out of every figure or
says something else (`Kind`), and which rows of which table they are, as one condition. It is shown
no calculation, so that the two are read apart. Only what both say of the data's own rows is
carried out by code (core.query.uncounted_evidence, `Uncounted.upheld`): of a rule that is read in
two ways, or that no calculation bears out, nothing changes.

A calculation can be left open for want of just this. A guide said that the two machines its
workshop tries parts on stand at no customer's place and are in no figure; every calculation of it
asked its owner which machines those are, so that none was left to bear the rule out, though the
rule by itself was read to the machines with no place, two of them (2026-12-30: 24 questions of 33
definitions, and 19 of 23 wrong answers of that business counted those two). Where the data has
such rows, and others (`Uncounted.told`), a definition left open is read again with which rows they
are, in the words the rule was read to (`Uncounted.said`; application.documents.
calculation_readings). It is held as any other is then, but is no proof of the rule: what it was
told, it was told (`Uncounted.told_to`, core.query.uncounted_evidence).

What the model writes, code holds (`_held`): the clause that says it stands in the statement, the
condition is of the columns of one table, and a code it names is one the column holds. What does
not hold is told back once. Two readings then have to say one thing of a rule, and where they part
a third says which of them it is with.
"""

import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import date, datetime
from itertools import combinations
from typing import Any, Literal, NamedTuple

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from core.documents.bearings import Bearing
from core.documents.model import DocumentStatement
from core.knowledge.json_columns import with_field_columns
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.rows_alike import Outcome
from core.prompts import text
from core.query.context import converse_within
from core.query.document_repeats import Fault, _held_by_none, _misquoted
from core.query.same_figures import conditions_alike, dates_of
from core.query.spec import Condition, ConditionTree, condition_columns
from core.query.tooluse import decoded
from core.query.written_sql import NotComputed, NotRead, Reader
from core.untrusted import BLOCK

PROMPT_VERSION = "documents-uncounted-1"
TOOL = "record_uncounted"
ANSWER_TOKENS = 6_000
# The role of the rules asked of (core.documents.bearings): what says which rows are counted.
COUNTS = "counts"
# The rules one document is asked of at most: a book of more has its first ones read.
MOST_RULES = 40
# How often a document is read, all at once; and once more where the two part on a rule, which is
# then what two of the three say of it.
READINGS = 2
# How often a reading is told what of it does not hold.
TOLD = 1
# How many calculations have to leave a rule's rows out for it to be carried out.
CALCULATIONS = 2

type Rows = Condition | ConditionTree
# What a rule says of the rows it names (prompts/documents/uncounted/system.md).
Kind = Literal["uncounted", "other"]


class RuleSaid(BaseModel):
    """One rule's answer."""

    model_config = ConfigDict(extra="forbid")

    n: int = Field(description="the number of the statement")
    kind: Kind
    quote: str = Field(
        default="",
        description="of `uncounted`: the clause that says those rows are in no figure, copied "
        "exactly",
    )
    condition: str = Field(
        default="",
        description="of `uncounted`: the rows left out, one SQL condition on the columns of one "
        "table, each table.column",
    )


class Answer(BaseModel):
    rules: list[RuleSaid] = []


class Counted(BaseModel):
    """A table whose rows calculations count without those a rule leaves out."""

    table: str
    # The joins to the row the rule is of: none for its own rows, and none where the two tables
    # have one relation.
    via: list[str] = Field(default=[], exclude_if=lambda v: not v)


class RowsOut(BaseModel):
    """What the data says of the rows a rule leaves out of its table, read once with what the
    calculations hold (core.query.uncounted_evidence)."""

    outcome: Outcome = "read"
    reason: str = Field(default="", exclude_if=lambda v: not v)
    # The rows there are, and those of them it leaves out: all that is read of a rule that too few
    # calculations carry out.
    rows: int = 0
    out: int = 0
    # Of those, the ones that a calculation which leaves the rule's rows out counts all the same.
    counted: int = 0
    # The rows none of them counts, by what they hold of the rule's columns, though neither this
    # rule nor another of its document leaves them out.
    unsaid: int = 0
    # The columns that no row but those left out has a value in: the day one was called off.
    only: list[str] = []
    scanned_bytes: int | None = None
    read_on: date | None = None

    @property
    def borne_out(self) -> bool:
        """Whether the rule and the calculations leave out the same rows, and there are some."""
        return self.outcome == "read" and self.out > 0 and not (self.counted or self.unsaid)


class Uncounted(BaseModel):
    """The rows of a table that a document's statement leaves out of every figure (`out`), with
    what the calculations read with it and the data say of them."""

    statement: str
    quote: str
    out: Condition | ConditionTree
    # The same as its reader wrote it, on the catalog's names.
    said: str = Field(default="", exclude_if=lambda v: not v)
    # The words of the calculations that leave them out with none of these rows told them, and
    # the tables that any count without them.
    by: list[str] = []
    tables: list[Counted] = []
    # The definitions that waited for them as they were read, each by a digest of what its document
    # says of it (core.query.uncounted_evidence.waiting): they were told them then.
    told_to: list[str] = Field(default=[], exclude_if=lambda v: not v)
    data: RowsOut | None = Field(default=None, exclude_if=lambda v: v is None)
    # What the data was read with (application.documents.statement_uncounted).
    on: str = Field(default="", exclude_if=lambda v: not v)

    @property
    def table(self) -> str:
        return condition_columns(self.out)[0][0]

    @property
    def upheld(self) -> bool:
        """Whether code carries it out (module doc)."""
        borne_out = self.data is not None and self.data.borne_out
        return len(self.by) >= CALCULATIONS and borne_out

    @property
    def told(self) -> bool:
        """Whether a definition left open is read again with these rows (module doc): some of the
        table's and not all, and none that a calculation carrying the rule out counts."""
        data = self.data
        if data is None or not self.said or data.outcome != "read":
            return False
        return 0 < data.out < data.rows and not data.counted


class DocumentUncounted(BaseModel):
    """What the rules of a document's analysis say of rows in no figure, kept beside it."""

    project_id: str
    document_id: str
    analysis_version: int
    model: str
    prompt_version: str = PROMPT_VERSION
    created_at: datetime
    kept: list[Uncounted] = []
    # The kind each rule was read as; the rules no two readings said one thing of, and why; and
    # what did not hold of those read as `other` once they were told of it.
    kinds: dict[str, Kind] = {}
    apart: dict[str, str] = Field(default={}, exclude_if=lambda v: not v)
    lost: dict[str, str] = Field(default={}, exclude_if=lambda v: not v)
    # The rules a call that did not answer was asked of: read again by the next run.
    unread: list[str] = Field(default=[], exclude_if=lambda v: not v)
    # What the statements and the catalog were as they were read.
    basis: str = ""


class RuleRead(NamedTuple):
    """One rule as one reading has it: its kind, the clause and the rows of one left out, and
    what did not hold of its first answer."""

    kind: Kind
    quote: str = ""
    out: Rows | None = None
    said: str = ""
    fault: str = ""


class Read(NamedTuple):
    """What the readings of a document's rules say together (DocumentUncounted)."""

    kept: list[Uncounted]
    kinds: dict[str, Kind]
    apart: dict[str, str]
    lost: dict[str, str]
    unread: list[str]


type Converse = Callable[[list[dict[str, Any]]], dict[str, Any] | None]


def asked(statements: Sequence[DocumentStatement], bearings: Iterable[Bearing]) -> list[int]:
    """The places of the rules that may leave rows out of every figure: those read to say which
    rows are counted, of everything the document defines."""
    every = {b.statement for b in bearings if b.every and b.role == COUNTS}
    return [i for i, s in enumerate(statements) if s.id in every][:MOST_RULES]


def request_text(
    statements: Sequence[DocumentStatement], sections: Mapping[int, str], places: Sequence[int]
) -> str:
    """What a call is asked: each part of the document that a rule asked of stands in, whole."""
    numbered = {*places}
    said: dict[int, list[dict[str, Any]]] = {
        statements[i].evidence.segment: [] for i in sorted(numbered)
    }
    for i, s in enumerate(statements):
        if (part := said.get(s.evidence.segment)) is not None:
            part.append({"n": i + 1, "says": s.text} if i in numbered else {"says": s.text})
    return json.dumps(
        {
            "sections": [
                {"heading": sections.get(at, "").strip(), "statements": said[at]}
                for at in sorted(said)
            ]
        },
        ensure_ascii=False,
    )


def tool_spec() -> dict[str, Any]:
    schema = Answer.model_json_schema()
    schema.pop("title", None)
    return {
        "toolSpec": {
            "name": TOOL,
            "description": "Record which rows each numbered statement leaves out of every figure.",
            "inputSchema": {"json": schema},
        }
    }


def asking(client: Any, model_id: str, shown: str) -> Converse:
    """Asks the model of the document, `shown`: the catalog as it reads it."""

    def ask(messages: list[dict[str, Any]]) -> dict[str, Any] | None:
        response = converse_within(
            client,
            "definitions",
            modelId=model_id,
            system=[
                {"text": text("documents/uncounted/system")},
                BLOCK,
                {"text": shown},
                {"cachePoint": {"type": "default"}},
            ],
            messages=messages,
            toolConfig={"tools": [tool_spec()], "toolChoice": {"tool": {"name": TOOL}}},
            inferenceConfig={"maxTokens": ANSWER_TOKENS},
        )
        blocks = response["output"]["message"]["content"]
        return next((b["toolUse"]["input"] for b in blocks if "toolUse" in b), None)

    return ask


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
) -> Read:
    """Which rows the rules at `places` leave out of every figure (module doc). `at_once`: runs
    the readings (a pool's map), None for one it did not wait for; `begin`: whether a call may
    begin now; `failed`: told of one that did not answer."""
    view = with_field_columns(snapshot)

    def one(_: int) -> dict[int, RuleRead | Fault]:
        if not begin():
            return {}
        try:
            return _once(ask, view, statements, sections, places, begin)
        except Exception as error:
            failed(error)
            return {}

    readings = [found or {} for found in at_once(one, range(READINGS))]

    def said(place: int) -> list[RuleRead | Fault]:
        return [found[place] for found in readings if place in found]

    if any(len(said(i)) == READINGS and _together(view, said(i)) is None for i in places):
        readings += [found or {} for found in at_once(one, [READINGS])]
    kept: list[Uncounted] = []
    kinds: dict[str, Kind] = {}
    apart: dict[str, str] = {}
    lost: dict[str, str] = {}
    unread: list[str] = []
    for place in places:
        rule, each = statements[place].id, said(place)
        if len(each) < READINGS:
            unread.append(rule)
        elif (alike := _together(view, each)) is None:
            apart[rule] = _parted(each)
        else:
            kinds[rule] = alike.kind
            if alike.out is not None:
                read_to = {"quote": alike.quote, "out": alike.out, "said": alike.said}
                kept.append(Uncounted(statement=rule, **read_to))
            elif alike.fault:
                lost[rule] = alike.fault
    return Read(kept, kinds, apart, lost, unread)


def _together(view: KnowledgeSnapshot, said: Sequence[RuleRead | Fault]) -> RuleRead | None:
    """What two readings of one rule say as one: the first two that do."""
    for a, b in combinations([x for x in said if isinstance(x, RuleRead)], 2):
        if a.out is None or b.out is None:
            if a.out is b.out:
                return a._replace(fault=a.fault or b.fault)
        elif conditions_alike(a.out, b.out, dates_of(view, a.out, b.out)):
            return a
    return None


def _parted(said: Sequence[RuleRead | Fault]) -> str:
    """What no two readings of a rule are alike in: what of one did not hold, else its kind, or
    the rows it leaves out."""
    lost = [x.code for x in said if isinstance(x, Fault)]
    kinds = {x.kind for x in said if isinstance(x, RuleRead)}
    return next(iter(lost), "kinds_apart" if len(kinds) > 1 else "rows_apart")


# ---- one reading ---------------------------------------------------------------------


def _once(
    ask: Converse,
    view: KnowledgeSnapshot,
    statements: Sequence[DocumentStatement],
    sections: Mapping[int, str],
    places: Sequence[int],
    begin: Callable[[], bool],
) -> dict[int, RuleRead | Fault]:
    """One reading of the rules at `places`: what does not hold told back, with those left out,
    while there is time."""
    given = request_text(statements, sections, places)
    messages: list[dict[str, Any]] = [{"role": "user", "content": [{"text": given}]}]
    found: dict[int, RuleRead | Fault] = {}
    for turn in range(TOLD + 1):
        wrote = ask(messages)
        for said in _answers(wrote):
            place = said.n - 1
            if place not in places or isinstance(before := found.get(place), RuleRead):
                continue
            now = _held(view, statements[place], said)
            if isinstance(now, RuleRead) and isinstance(before, Fault):
                now = now._replace(fault=before.code)
            found[place] = now
        left = [i for i in places if not isinstance(found.get(i), RuleRead)]
        if not left or turn == TOLD or not begin():
            break
        messages += _sent_back(wrote or {}, {i: found.get(i) for i in left}, turn + 1)
    return found


def _answers(wrote: dict[str, Any] | None) -> list[RuleSaid]:
    """The rules answered, each that is of its form: one that is not fails no other."""
    rules = decoded(wrote or {}, overclosed=True).get("rules")
    found = []
    for each in rules if isinstance(rules, list) else []:
        try:
            found.append(RuleSaid.model_validate(each))
        except ValidationError:
            continue
    return found


def _sent_back(
    wrote: dict[str, Any], left: Mapping[int, RuleRead | Fault | None], n: int
) -> list[dict[str, Any]]:
    told = "Of these the answer does not hold:\n" + "\n".join(
        f"- {place + 1}: " + (x.said if isinstance(x, Fault) else "it is not answered")
        for place, x in left.items()
    )
    told += (
        "\nAnswer these statements again, and no others. Where the words or the catalog do not "
        "tell which rows those are, the statement is `other`; nothing is filled in to make it hold."
    )
    call = {"toolUseId": f"{TOOL}_sent_back_{n}", "name": TOOL, "input": wrote}
    result = {"toolUseId": call["toolUseId"], "content": [{"text": told}], "status": "error"}
    return [
        {"role": "assistant", "content": [{"toolUse": call}]},
        {"role": "user", "content": [{"toolResult": result}]},
    ]


def _held(view: KnowledgeSnapshot, rule: DocumentStatement, said: RuleSaid) -> RuleRead | Fault:
    """What is held of one rule's answer, or what of it does not hold."""
    if said.kind == "other":
        return RuleRead("other")
    if not said.quote.strip() or not said.condition.strip():
        return Fault("not_said", "a statement of the kind `uncounted` has a quote and a condition")
    if (fault := _misquoted(rule, {"quote": said.quote})) is not None:
        return fault
    try:
        rows = Reader(view).rows(said.condition)
    except NotRead as unread:
        return Fault("not_read", str(unread))
    except NotComputed as uncomputed:
        return Fault("not_computed", f"no question keeps rows by {uncomputed}")
    if len({table for table, _ in condition_columns(rows)}) != 1:
        return Fault(
            "of_many_tables",
            "`condition` is of the columns of one table: the one whose column says it",
        )
    if (fault := _held_by_none(view, rows)) is not None:
        return fault
    return RuleRead("uncounted", said.quote.strip(), rows, said.condition.strip())
