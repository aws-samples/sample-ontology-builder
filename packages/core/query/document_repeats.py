"""The rows of a table that a document says are one thing written again, read once with it.

"Two sheets of one number are one answer, and the later is void" is of every number made of those
rows: how many there were, what they came to, how late they were. It was given to each question as
the words of a rule, and whoever wrote the question's spec decided again whether the rule touched
it, and how: right in one language and wrong in another, of one question. Nothing of it is the
question's to decide. Which table holds the rows, which of its columns say that two of them are
one thing, which of them is taken: all of it is said by the document and told by the catalog, once.

So the rules a document's own reading found to say how rows that repeat are counted (core.
documents.bearings: `once`), and which rows are counted (`counts`), are put to its model with the
catalog (`read`). Each is one of four (`Kind`). Two of them are kept for code to carry out
wherever those rows are counted (`Repeats`):

- `rows`: several rows of one table are one thing written again, and one of them is taken: the
  columns they are alike in, and the order that says which, where a column holds it (spec.OneRow,
  definition table cond.one_row);
- `left_out`: a row that repeats another says so itself, in a column of its own that names the
  other or marks the copy: the condition it is told by.

The others are kept as no more than read. A `figure` takes one of several rows that each record
something, and other numbers take them all (a reader who came twice on one day is one visitor of
that day, and a club is one club however many members a table lists): put on every number of those
rows it would be wrong of all but one.

What the model writes, code holds (`_held`): the clause that says it stands in the statement; its
columns are of one table of the catalog; what says that two rows are one thing is no key each row
has its own of, no size and no day alone (core.query.document_one_row.astray); an order is quoted,
and is by no key that only tells rows apart: a number given in turn says which row came first only
where the words say so. What does not hold is told back once, and so is a size beside a key: what
is then written again is what the words say (document_one_row.BY_SIZE). Two readings have to say one
thing of a rule for it to be kept; where they part, a third says which of them it is with.

And one of two things has to bear it out (`Repeats.upheld`). Where the words put the rows in an
order that a column holds, their own words do: they name no other thing than the rows are said to
be of. Where no column says which row is taken, the data does: the rows of one thing are alike
throughout, as what was written twice is and the parts of a whole are not (core.knowledge.
rows_alike). A business seldom calls the number its rows share what the catalog calls it, and then
nothing but the data tells. What two people wrote, or one by two ways, is never alike throughout:
it is told apart by who wrote it, how and when. There the words have to say more, that the rows
are alike in how much each of them records too ("the same shelf, day and number of books"), and
the data that they differ in no other number (`Repeats.borne_out`).
"""

import json
from collections.abc import Callable, Iterable, Mapping, Sequence, Set
from datetime import datetime
from itertools import combinations, takewhile
from typing import Any, Literal, NamedTuple

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from core.documents.model import DocumentStatement
from core.knowledge.json_columns import with_field_columns
from core.knowledge.model import KnowledgeSnapshot, TableKnowledge
from core.knowledge.rows_alike import RowsAlike
from core.prompts import text
from core.query.context import converse_within
from core.query.document_names import letters
from core.query.document_one_row import (
    BY_SIZE,
    OneRowSaid,
    astray,
    one_pick,
    sizes_among,
    thing_said,
)
from core.query.document_one_row import read as read_row
from core.query.document_things import Words
from core.query.same_figures import conditions_alike, dates_of
from core.query.spec import (
    Condition,
    ConditionTree,
    OneRow,
    RowOrder,
    column_leaves,
    condition_columns,
)
from core.query.tooluse import decoded
from core.query.written_sql import NotComputed, NotRead, Reader
from core.untrusted import BLOCK

PROMPT_VERSION = "documents-repeats-1"
TOOL = "record_repeats"
ANSWER_TOKENS = 12_000
# The roles of the rules asked of (core.documents.bearings): what says that rows repeat, and what
# says which rows are counted, for the one the role was not read right of.
ONCE, COUNTS = "once", "counts"
# The rules one call answers, and the calls one reading of a document makes at most: a book past
# them has the rules of its first ones read.
RULES_AT_ONCE = 60
MOST_CALLS = 4
# How often a document is read, all at once; and once more where the two part on a rule, which is
# then what two of the three say of it.
READINGS = 2
# How often a reading is told what of it does not hold.
TOLD = 1

type Rows = Condition | ConditionTree
# What a rule says of the rows of a table (prompts/documents/repeats/system.md).
Kind = Literal["rows", "left_out", "figure", "other"]


class RowsSaid(BaseModel):
    """The several rows of one thing, one of which is taken."""

    model_config = ConfigDict(extra="forbid")

    quote: str = Field(
        description="the clause that says the rows are one thing and one of them is taken, copied "
        "exactly"
    )
    each: list[str] = Field(
        min_length=1,
        max_length=4,
        description="the columns that say two rows are one thing: alike in all of them they are. "
        "Each table.column, all of one table",
    )
    which: str = Field(
        default="",
        description="the clause that says which of them is taken (the first, the last), copied "
        "exactly; empty where the words say no more than that they count once",
    )
    order: list[str] = Field(
        default=[],
        max_length=5,
        description="the columns that hold that order, the deciding one first: `table.column DESC` "
        "for the last, `table.column ASC` for the first. Empty where the words say none, and where "
        "no column holds it",
    )
    among: str | None = Field(
        default=None,
        description="only where the words say that some of these rows cannot be the one taken: "
        "those that can, one SQL condition on that table's own columns",
    )
    among_said: str | None = Field(
        default=None, description="of `among`: the clause that says so, copied exactly"
    )


class LeftOutSaid(BaseModel):
    """The rows that repeat another, and say so themselves."""

    model_config = ConfigDict(extra="forbid")

    quote: str = Field(description="the clause that says such a row is not counted, copied exactly")
    condition: str = Field(
        description="the rows left out: one SQL condition on that table's own columns, each "
        "table.column"
    )


class RuleSaid(BaseModel):
    """One rule's answer."""

    model_config = ConfigDict(extra="forbid")

    n: int = Field(description="the number of the statement")
    kind: Kind
    rows: RowsSaid | None = Field(default=None, description="of `rows` alone")
    left_out: LeftOutSaid | None = Field(default=None, description="of `left_out` alone")


class Answer(BaseModel):
    rules: list[RuleSaid] = []


class Repeats(BaseModel):
    """What a document says of the rows of one table that are one thing written again, held to
    its words and to the catalog: one of them is taken (`row`), or those that say so themselves
    are left out (`left_out`)."""

    # The statements that say it, that whose clause is quoted first.
    statements: list[str] = Field(min_length=1)
    quote: str
    # `rows`: the row taken, of no order where the words say none or no column holds it; the
    # clause that says which, where one does; and whether a statement names, as the knowledge
    # does, what the rows are alike in.
    row: OneRow | None = Field(default=None, exclude_if=lambda v: v is None)
    which: str = Field(default="", exclude_if=lambda v: not v)
    told: bool = Field(default=True, exclude_if=bool)
    left_out: Condition | ConditionTree | None = Field(default=None, exclude_if=lambda v: v is None)
    # What the rows of one thing are alike in, read of the data once it was kept
    # (application.documents.statement_repeats).
    data: RowsAlike | None = Field(default=None, exclude_if=lambda v: v is None)

    @property
    def table(self) -> str:
        if self.row is not None:
            return self.row.table
        assert self.left_out is not None
        return condition_columns(self.left_out)[0][0]

    @property
    def upheld(self) -> bool:
        """Whether code carries it out (module doc). Of rows in no order that nothing has
        several of so far, that they are named in the words bears it out: it changes no number
        yet."""
        if self.row is None or self.row.by is not None:
            return True
        if self.data is None or not self.data.read:
            return False
        return self.data.written_again if self.data.things else self.told

    def borne_out(self, sizes: Set[str]) -> bool:
        """Whether code carries it out, by which columns of its table are sizes too (module doc):
        what no reader of the document alone knows."""
        if self.upheld or self.row is None:
            return self.upheld
        by_size = self.told and not sizes.isdisjoint(self.row.each)
        return by_size and self.measured and sizes.isdisjoint(self.data.apart if self.data else ())

    @property
    def measured(self) -> bool:
        """Whether the data was read, and has things of several rows."""
        return self.data is not None and self.data.read and self.data.things > 0


class DocumentRepeats(BaseModel):
    """What the rules of a document's analysis say of rows that repeat, kept beside it."""

    project_id: str
    document_id: str
    analysis_version: int
    model: str
    prompt_version: str = PROMPT_VERSION
    created_at: datetime
    kept: list[Repeats] = []
    # The kind each rule was read as; the rules no two readings said one thing of, and why; and
    # what did not hold of those read as `other` once they were told of it.
    kinds: dict[str, Kind] = {}
    apart: dict[str, str] = Field(default={}, exclude_if=lambda v: not v)
    lost: dict[str, str] = Field(default={}, exclude_if=lambda v: not v)
    # The rules a call that did not answer was asked of: read again by the next run.
    unread: list[str] = Field(default=[], exclude_if=lambda v: not v)
    # What the statements, their roles and the catalog were as they were read.
    basis: str = ""


class Fault(NamedTuple):
    """What of a rule's answer does not hold, as the model is told it."""

    code: str
    said: str


class RuleRead(NamedTuple):
    """One rule as one reading has it: its kind, what is held of it where it is one of the two
    kept, and what did not hold of its first answer."""

    kind: Kind
    held: Repeats | None = None
    fault: str = ""


class Read(NamedTuple):
    """What the readings of a document's rules say together: what is kept; the kind each rule is
    read as; the rules kept by none, and why; what did not hold of those read as something else
    once told; and those no reading answered."""

    kept: list[Repeats]
    kinds: dict[str, Kind]
    apart: dict[str, str]
    lost: dict[str, str]
    unread: list[str]


# The rules of one call, by their places among the statements.
type Part = list[int]
type Converse = Callable[[list[dict[str, Any]]], dict[str, Any] | None]


def asked(statements: Sequence[DocumentStatement], roles: Mapping[str, str | None]) -> list[Part]:
    """The rules each call is asked of, none for a document no rule of which says that something
    is counted once: its other rules say which rows are counted, of whatever kind. `roles`: what
    of the computing each statement says, by its id."""
    of = [roles.get(s.id) for s in statements]
    if ONCE not in of:
        return []
    # What stands together is asked together, those that say it before the rest.
    first = {s.evidence.segment for s, role in zip(statements, of, strict=True) if role == ONCE}
    places = [i for i, role in enumerate(of) if role in (ONCE, COUNTS)]
    places.sort(key=lambda i: (statements[i].evidence.segment not in first, i))
    kept = places[: MOST_CALLS * RULES_AT_ONCE]
    return [kept[at : at + RULES_AT_ONCE] for at in range(0, len(kept), RULES_AT_ONCE)]


def keys_text(view: KnowledgeSnapshot) -> str:
    """The key of each table no two of whose rows share it, and how many rows it has: what the
    catalog a calculation is read onto (core.query.document_calculation.catalog_text) leaves
    out."""
    return "KEYS " + json.dumps(
        {
            f"{t.database}.{t.name}": {
                **({"key": t.key_columns} if t.key_verified and t.key_columns else {}),
                **({"rows": t.rows} if t.rows is not None else {}),
            }
            for t in view.tables
        },
        ensure_ascii=False,
    )


def request_text(
    statements: Sequence[DocumentStatement],
    sections: Mapping[int, str],
    roles: Mapping[str, str | None],
    part: Part,
) -> str:
    """What one call is asked: each part of the document a rule of it stands in, with its other
    statements where one of them says that something is counted once."""
    numbered = {*part}
    whole = {s.evidence.segment for s in statements if roles.get(s.id) == ONCE}
    said: dict[int, list[dict[str, Any]]] = {}
    for i, s in enumerate(statements):
        at = s.evidence.segment
        if i in numbered:
            said.setdefault(at, []).append({"n": i + 1, "says": s.text})
        elif at in whole and any(statements[n].evidence.segment == at for n in numbered):
            said.setdefault(at, []).append({"says": s.text})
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
            "description": "Record what each numbered statement says of rows that repeat.",
            "inputSchema": {"json": schema},
        }
    }


def asking(client: Any, model_id: str, shown: str, keys: str) -> Converse:
    """Asks the model of the document, `shown`: the catalog as it reads it."""

    def ask(messages: list[dict[str, Any]]) -> dict[str, Any] | None:
        response = converse_within(
            client,
            "definitions",
            modelId=model_id,
            system=[
                {"text": text("documents/repeats/system")},
                BLOCK,
                {"text": shown},
                {"text": keys},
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
    roles: Mapping[str, str | None],
    snapshot: KnowledgeSnapshot,
    ask: Converse,
    *,
    at_once: Callable[[Callable[[Part], Any], Iterable[Part]], Iterable[Any]] = map,
    begin: Callable[[], bool] = lambda: True,
    failed: Callable[[Exception], None] = lambda _: None,
) -> Read:
    """What the rules of `statements` say of rows that repeat (module doc). `at_once`: runs the
    calls (a pool's map), None for one it did not wait for; `begin`: whether a call may begin
    now; `failed`: told of one that did not answer."""
    parts = asked(statements, roles)
    view = with_field_columns(snapshot)

    def one(part: Part) -> dict[int, RuleRead | Fault] | None:
        if not begin():
            return None
        try:
            return _once(ask, view, statements, sections, roles, part, begin)
        except Exception as error:
            failed(error)
            return None

    each = [(place, x) for found in at_once(one, parts * READINGS) for place, x in _said(found)]
    said = {i: [x for place, x in each if place == i] for part in parts for i in part}
    parted = {i for i, x in said.items() if len(x) == READINGS and _told_alike(view, x) is None}
    settling = [part for part in parts if parted & {*part}]
    for found in at_once(one, settling):
        for place, x in _said(found):
            said[place].append(x)
    kept: list[Repeats] = []
    kinds: dict[str, Kind] = {}
    apart: dict[str, str] = {}
    lost: dict[str, str] = {}
    unread: list[str] = []
    for place in sorted(said):
        rule = statements[place].id
        if len(said[place]) < READINGS:
            unread.append(rule)
        elif (alike := _told_alike(view, said[place])) is None:
            apart[rule] = _parted(said[place])
        else:
            kinds[rule] = alike.kind
            if alike.held is not None:
                kept.append(alike.held)
            elif alike.fault:
                lost[rule] = alike.fault
    one_each, clashing = _of_each(view, kept)
    stands = {s.id: i for i, s in enumerate(statements)}
    one_each.sort(key=lambda x: min(stands[rule] for rule in x.statements))
    return Read(one_each, kinds, apart | clashing, lost, unread)


def _said(found: dict[int, RuleRead | Fault] | None) -> list[tuple[int, RuleRead | Fault]]:
    return [*(found or {}).items()]


def _told_alike(view: KnowledgeSnapshot, said: Sequence[RuleRead | Fault]) -> RuleRead | None:
    """What two readings of one rule say as one: the first two that do."""
    read_ = [x for x in said if isinstance(x, RuleRead)]
    return next((x for a, b in combinations(read_, 2) if (x := _together(view, a, b))), None)


def _together(view: KnowledgeSnapshot, a: RuleRead, b: RuleRead) -> RuleRead | None:
    held = _both(view, a.held, b.held) if a.held and b.held else None
    if a.kind != b.kind or (a.held is not None and held is None):
        return None
    return RuleRead(a.kind, held, a.fault or b.fault)


def _parted(said: Sequence[RuleRead | Fault]) -> str:
    """What no two readings of a rule are alike in: what of one did not hold, else its kind, or
    what is held of it."""
    lost = [x.code for x in said if isinstance(x, Fault)]
    kinds = {x.kind for x in said if isinstance(x, RuleRead)}
    return next(iter(lost), "kinds_apart" if len(kinds) > 1 else "readings_apart")


def _both(view: KnowledgeSnapshot, a: Repeats, b: Repeats) -> Repeats | None:
    """What two readings say of the same rows, None where it is not one thing. Of the order that
    says which is taken, as much as both do: a column one of them names further decides between
    rows that the words say no more of."""
    if a.row is None or b.row is None:
        return a if _one(view, a, b) else None
    pairs = zip(a.row.order(), b.row.order(), strict=False)
    order = [x for x, _ in takewhile(lambda pair: pair[0] == pair[1], pairs)]
    one = a.model_copy(update={"row": _in_order(a.row, order)})
    return one if _one(view, one, b.model_copy(update={"row": _in_order(b.row, order)})) else None


def _in_order(row: OneRow, order: Sequence[tuple[str, bool]]) -> OneRow:
    said = [RowOrder(column=name, earliest=least) for name, least in order]
    first = said[0] if said else None
    by, earliest = (first.column, first.earliest) if first else (None, False)
    return row.model_copy(update={"by": by, "earliest": earliest, "then": said[1:]})


def _one(view: KnowledgeSnapshot, a: Repeats, b: Repeats) -> bool:
    """Whether two of them say the same of the same rows."""
    if a.row is not None and b.row is not None:
        return one_pick(a.row, b.row, dates_of(view, *a.row.among, *b.row.among))
    if a.left_out is None or b.left_out is None:
        return False
    return conditions_alike(a.left_out, b.left_out, dates_of(view, a.left_out, b.left_out))


def _of_each(
    view: KnowledgeSnapshot, kept: Sequence[Repeats]
) -> tuple[list[Repeats], dict[str, str]]:
    """Each thing the rules say, once: with all the statements that say it, the one that says
    which row is taken before one that says no more than that the rows are one thing. Two that
    take another row of the same thing are neither's to carry out."""
    found: list[Repeats] = []
    for one in sorted(kept, key=lambda r: r.row is not None and r.row.by is None):
        for i, x in enumerate(found):
            if (joined := _joined(view, x, one)) is not None:
                ids = list(dict.fromkeys([*x.statements, *one.statements]))
                told = x.told or one.told
                found[i] = joined.model_copy(update={"statements": ids, "told": told})
                break
        else:
            found.append(one)
    things = [x.row and (x.row.table, frozenset(x.row.each)) for x in found]
    left: list[Repeats] = []
    clashing: dict[str, str] = {}
    for x, thing in zip(found, things, strict=True):
        if thing is not None and things.count(thing) > 1:
            clashing |= dict.fromkeys(x.statements, "rules_apart")
        else:
            left.append(x)
    return left, clashing


def _joined(view: KnowledgeSnapshot, kept: Repeats, one: Repeats) -> Repeats | None:
    """What two rules say as one, None where they say another thing: `one` may say no more than
    that the rows are one thing, and of an order in which they are put as much is kept as both
    say."""
    if _one(view, kept, one):
        return kept
    a, b = kept.row, one.row
    if a is None or b is None or (a.table, {*a.each}) != (b.table, {*b.each}):
        return None
    if b.by is None and not b.among:
        return kept
    both = _both(view, kept, one)
    return both if both and both.row and both.row.by is not None else None


# ---- one reading ---------------------------------------------------------------------


def _once(
    ask: Converse,
    view: KnowledgeSnapshot,
    statements: Sequence[DocumentStatement],
    sections: Mapping[int, str],
    roles: Mapping[str, str | None],
    part: Part,
    begin: Callable[[], bool],
) -> dict[int, RuleRead | Fault]:
    """One reading of the rules of `part`, by their places: what does not hold told back, with
    those left out, while there is time."""
    given = request_text(statements, sections, roles, part)
    messages: list[dict[str, Any]] = [{"role": "user", "content": [{"text": given}]}]
    found: dict[int, RuleRead | Fault] = {}
    for turn in range(TOLD + 1):
        wrote = ask(messages)
        for said in _answers(wrote):
            place = said.n - 1
            if place not in part or isinstance(before := found.get(place), RuleRead):
                continue
            answered = {before.code} if isinstance(before, Fault) else set[str]()
            now = _held(view, statements[place], said, answered)
            if isinstance(now, RuleRead) and isinstance(before, Fault):
                now = now._replace(fault=before.code)
            found[place] = now
        left = [i for i in part if not isinstance(found.get(i), RuleRead)]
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
        "tell what a kind needs, the statement is `other`; nothing is filled in to make it hold."
    )
    call = {"toolUseId": f"{TOOL}_sent_back_{n}", "name": TOOL, "input": wrote}
    result = {"toolUseId": call["toolUseId"], "content": [{"text": told}], "status": "error"}
    return [
        {"role": "assistant", "content": [{"toolUse": call}]},
        {"role": "user", "content": [{"toolResult": result}]},
    ]


# ---- held to the words and to the catalog --------------------------------------------


def _held(
    view: KnowledgeSnapshot, rule: DocumentStatement, said: RuleSaid, answered: Set[str]
) -> RuleRead | Fault:
    """What is held of one rule's answer, or what of it does not hold. `answered`: what the
    answer before it was told of."""
    if said.kind not in ("rows", "left_out"):
        return RuleRead(said.kind)
    try:
        if said.kind == "left_out":
            if said.left_out is None:
                return Fault("not_said", "a statement of the kind `left_out` says its `left_out`")
            return _of_left_out(view, rule, said.left_out)
        if said.rows is None:
            return Fault("not_said", "a statement of the kind `rows` says its `rows`")
        return _of_rows(view, rule, said.rows, answered)
    except NotRead as unread:
        return Fault("not_read", str(unread).replace("`one_row`", "`rows`"))
    except NotComputed as uncomputed:
        return Fault("not_computed", f"no question keeps rows by {uncomputed}")


def _of_rows(
    view: KnowledgeSnapshot, rule: DocumentStatement, said: RowsSaid, answered: Set[str]
) -> RuleRead | Fault:
    quoted = {"quote": said.quote, "which": said.which, "among_said": said.among_said or ""}
    if (fault := _misquoted(rule, quoted)) is not None:
        return fault
    if said.order and not said.which.strip():
        return Fault(
            "order_unsaid",
            "`order` puts the rows in an order, and `which` quotes no clause that says which of "
            "them is taken. Where the words say none, `order` is empty",
        )
    if (said.among or "").strip() and not (said.among_said or "").strip():
        return Fault(
            "among_unsaid",
            "`among` leaves rows out before one is taken, and `among_said` quotes no clause that "
            "says they cannot be it",
        )
    row = read_row(
        Reader(view),
        OneRowSaid(
            quote=said.quote,
            each=said.each,
            order=said.order,
            among=said.among,
            among_said=said.among_said,
        ),
    )
    table = view.table(row.table)
    if (key := _own_key(table)) is not None and row.by == key:
        return Fault(
            "order_by_key",
            f"{table.name}.{key} tells its rows apart, and is put in no order by the words: a "
            "number given in turn says nothing of which row was written first. Where no other "
            "column holds the order the words say, `order` is empty",
        )
    told = _astray(view, row, rule, said.quote, answered)
    if isinstance(told, Fault):
        return told
    held = Repeats(
        statements=[rule.id], quote=said.quote, row=row, which=said.which.strip(), told=told
    )
    return RuleRead("rows", held)


def _own_key(table: TableKnowledge) -> str | None:
    """The column each row of a table has its own of, but a time: that is an order by itself."""
    if not table.key_verified or len(table.key_columns) != 1:
        return None
    [key] = table.key_columns
    return key if all(c.role != "time" for c in table.columns if c.name == key) else None


def _astray(
    view: KnowledgeSnapshot,
    row: OneRow,
    rule: DocumentStatement,
    quote: str,
    answered: Set[str],
) -> bool | Fault:
    """Whether the statement names what the rows are alike in, or what of the row does not hold
    to it. That it names nothing of it by a name the knowledge has is no fault. That it names
    another thing instead is one only of rows in an order: of others the data tells (`upheld`)."""
    name, each = view.table(row.table).name, ", ".join(row.each)
    words, said = Words("", rule.text, "", rule.text), [quote, rule.text]
    faults = dict(astray(view, row, said, words, frozenset(), answered))
    told = faults.pop("one_row_unsaid", None) is None
    if not told and row.by is not None:
        others = thing_said(view, row, said, words, frozenset()).others
        named = "; ".join(f"{c} ({', '.join(sorted(called))})" for c, called in others.items())
        if named:
            another = f"the words name another thing of {name} than {each} tells: {named}"
            return Fault("one_row_unsaid", another)
    why = {
        "one_row_of_one": f"no two rows of {name} are alike in {each}, so none repeats another",
        "one_row_of_no_thing": f"{each} does not tell which thing a row of {name} is of: a size "
        "tells it of nothing, and a day alone of all the rows of that day",
        "one_row_by_another": f"`order` is by {name}.{row.by}, and the words name another date "
        "of the rows. A clause that names a date in passing is quoted without it",
        BY_SIZE: f"`each` has {', '.join(sizes_among(view, row))} in it, a size. Where the "
        "statement says that rows of one thing are the same in it too, as in the rest of `each`, "
        "the answer is right as it stands: write the same again. Where it does not, it is left "
        "out of `each`: rows of one thing that differ in it would each count",
    }
    return next((Fault(code, why[code]) for code in faults), told)


def _of_left_out(
    view: KnowledgeSnapshot, rule: DocumentStatement, said: LeftOutSaid
) -> RuleRead | Fault:
    if (fault := _misquoted(rule, {"quote": said.quote})) is not None:
        return fault
    rows = Reader(view).rows(said.condition)
    read_ = condition_columns(rows)
    if len({table for table, _ in read_}) != 1:
        return Fault(
            "of_many_tables",
            "`condition` is of the columns of one table: the one whose rows are left out",
        )
    if (fault := _held_by_none(view, rows)) is not None:
        return fault
    return RuleRead("left_out", Repeats(statements=[rule.id], quote=said.quote, left_out=rows))


def _held_by_none(view: KnowledgeSnapshot, rows: Rows) -> Fault | None:
    """That a column is held to a value it holds none of, of one whose values are known."""
    for c in column_leaves([rows]):
        column = next((x for x in view.table(c.table).columns if x.name == c.column), None)
        if column is None or not column.values or c.op not in ("=", "in", "!=", "not in"):
            continue
        asked_of = [c.value] if isinstance(c.value, str) else c.value
        known = {*column.values, *column.value_labels}
        if missing := [v for v in asked_of if v not in known]:
            return Fault(
                "value_unheld",
                f"{c.column} holds no {', '.join(missing)}. It holds "
                f"{', '.join(column.values[:12])}",
            )
    return None


def _misquoted(rule: DocumentStatement, quoted: Mapping[str, str]) -> Fault | None:
    words = letters(rule.text)
    for name, clause in quoted.items():
        if not clause.strip() and name != "quote":
            continue
        if not letters(clause) or letters(clause) not in words:
            return Fault(
                "misquoted",
                f"`{name}` quotes what the statement does not say: {clause!r}. It is copied "
                "exactly from the statement itself",
            )
    return None
