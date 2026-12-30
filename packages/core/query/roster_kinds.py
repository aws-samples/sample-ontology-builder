"""Of a table listing every registered thing it is by, the kinds registered beside them that it is
no table of.

"Deliveries by driver", with every driver in it as a document has it, came with a row for everyone
the company employs: what registers a driver is the table of the staff (plan/roster.py), and the
office workers stood in the answer with nothing beside their names. The table is by driver, and
they are not drivers. Which of the registered things it is by is said by no key and no join: by a
column of theirs (a role, a type), read against the word the question calls them by.

So the code looks, where such a table has more than a few rows with nothing (FEW), and what
registers its things is another table than the one counted. One query more asks of each kind those
have (kind_columns: a column whose every value the catalog knows) how many are registered, and how
many of them the counted rows name, by the relationship the table was made by and on any day,
whatever the question's period and conditions (measuring). A kind none of whose things was ever
named, beside kinds that were, is what an office worker is to the deliveries (told_apart). It is
also what a shop in a region just opened is, which belongs in the table: what the rows show is no
definition of the business, and nothing is left out by it alone. One short request reads whether
the question's word, or a document's rule, is of that kind (`read_kinds`), told what was measured.
Only where some such kind stands beside is it made, and every other question is asked and sent
as before.

What is left out is a mark on the breakdown (Dimension.unlisted), held on the rows that register
the things and never on the counted ones, not a condition of the question's. A condition would
be shown to whoever writes a follow-up, and be held there to figures that are of no table by
driver; and an answer run again, once an office worker has made a delivery, would leave it out of
the count unsaid. By the mark nothing counted can change, only a figure of how many rows there are
(a percentile among them), and the code checks that none did: the rows of the second query are the
first's less some with nothing in them, or the answer stands (only_fewer). It is not kept for a
follow-up, which may ask for the rest of the staff: that one is read with its own words.

The answer says what the word was read as, how many were left out and of which kinds
(roster.never_named). It stands as it was where no such kind is found or none is left out, where
the question itself has a condition on the column, where the request or a query fails, and where
the rows shown are the first few alone or cut. What is measured is of the rows its asker may read.
"""

import json
import logging
import math
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from core.analysis.athena import QueryResult
from core.bedrock import SHORT_ANSWER_TOKENS, tokens_of
from core.knowledge.labels import labelled, table_label
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot
from core.knowledge.sql import is_number, is_time
from core.prompts import text
from core.query.context import converse_within
from core.query.document_names import letters
from core.query.key_names import name_of
from core.query.notes import Note, note
from core.query.plan.bound import BoundRoster
from core.query.plan.expression import condition_columns
from core.query.shown_values import column_labels
from core.query.spec import (
    ColumnRef,
    Dimension,
    Measure,
    QuerySpec,
    RowsFigure,
    RowsHaving,
    RowsIn,
    Unlisted,
)
from core.query.spec_result import zero
from core.query.subjects import own_key
from core.query.whole_list import Whole, listing_rules
from core.untrusted import BLOCK

log = logging.getLogger(__name__)

# Rows with nothing that such a table is asked for: of the tables listed whole in two evaluations,
# nearly all with one or two were right, and nearly all more than half empty wrong (2026-12-31).
FEW = 2
# The columns one query reads and one request is told of, at most, in the catalog's order.
MOST_COLUMNS = 8
# What a breakdown by presence calls a thing the counted rows name (plan/lower_nodes.py).
NAMED = "있음"
TOOL = "record_kinds"


@dataclass(frozen=True)
class Group:
    """Registered things alike in all a measuring query asks of them: what each of its breakdowns
    holds of them, what its SQL shows that is called (None: nothing), and how many they are."""

    values: tuple[Any, ...]
    names: tuple[str | None, ...]
    number: int


@dataclass(frozen=True)
class Kind:
    """The registered things of one value of a column, how many of them the counted rows name, and
    what the table the value refers to calls it."""

    value: str
    registered: int
    named: int
    called: str = ""


@dataclass(frozen=True)
class Kinds:
    """A column putting the registered things in kinds, one of them never named at least; `empty`,
    how many hold no value of it."""

    column: str
    kinds: tuple[Kind, ...]
    empty: int = 0

    @property
    def never(self) -> list[Kind]:
        return [k for k in self.kinds if not k.named]


@dataclass(frozen=True)
class Left:
    """The kinds a table has no row of, and the word its things are called by, which is of none of
    them."""

    of: Kinds
    values: tuple[str, ...]
    called: str


def system() -> str:
    return text("query/roster-kinds/system")


def kind_columns(snapshot: KnowledgeSnapshot, roster: BoundRoster) -> list[ColumnKnowledge]:
    """The columns of the table registering the things of an answer that may put them in kinds:
    of values all known to the catalog (listed, labelled, or of a code list), and no key, name,
    date or number of their own, but a reference to a table that names what each value is; the
    codes among them first. Not one the question itself has a condition on: it says which kinds it
    is of."""
    table = roster.table.knowledge
    said = {c.name for _, f in roster.filters for c in condition_columns(f) if not c.via}
    telling = {*table.key_columns, *table.names, *table.names.values()}
    telling |= {*table.repeated_names, *table.repeated_names.values()}
    lists = {d.id: d.values for d in snapshot.code_domains}

    def tells(c: ColumnKnowledge) -> bool:
        listed = {*c.values, *c.value_labels, *lists.get(c.code_domain or "", {})}
        if c.name in telling | said or c.partition_key or is_time(c) or len(listed) < 2:
            return False
        elsewhere = name_of(snapshot, table.id, c.name)
        if c.code_domain or (elsewhere is not None and elsewhere[0] != table.id):
            return True
        if c.role in ("identifier", "measure"):
            return False
        return c.role == "code" or bool(c.value_labels) or not is_number(c.type)

    found = [c for c in table.columns if tells(c)]
    return sorted(found, key=lambda c: c.role not in ("code", "dimension"))[:MOST_COLUMNS]


def measuring(roster: BoundRoster, columns: Sequence[ColumnKnowledge]) -> QuerySpec | None:
    """How many of the registered things are of each kind of `columns`, those the counted rows
    name apart from those they never do, as a query of the table that registers them: by the
    relationships the answer was made by, over every day. None where a row is not named by one
    key of its own."""
    table = roster.table
    key = own_key(table.knowledge)
    ways = roster.named_by
    if key is None or any([parent for _, parent in way[-1].pairs] != [key] for way in ways):
        return None

    def named(way: Sequence[Any]) -> Dimension:
        *before, last = way
        by = ColumnRef(table=last.child, column=last.pairs[0][0], via=[j.id for j in before])
        some = RowsHaving(
            aggregation="made", figures=[RowsFigure(aggregation="count")], op=">=", value=1, by=by
        )
        counted = way[0].child
        rows = RowsIn(table=counted, subject=table.id, within="ever", having=some)
        return Dimension(table=counted, label="named", rows_in=rows)

    kinds = [Dimension(table=table.id, column=c.name, label=c.name) for c in columns]
    return QuerySpec(
        answerable=True,
        measures=[Measure(table=table.id, aggregation="count", label="registered")],
        dimensions=[*kinds, *map(named, ways)],
    )


def told_apart(columns: Sequence[ColumnKnowledge], groups: Sequence[Group]) -> list[Kinds]:
    """The columns by which some kind of the registered things was never named beside another that
    was, of the `groups` measured: by each column, then by whether each table counted names them.
    A column of nearly as many values as there are things tells one from another, not a kind from
    another: two of each or more, on the whole."""
    found = []
    for i, c in enumerate(columns):
        registered, named = Counter[str](), Counter[str]()
        called: dict[str, str] = {}
        empty = 0
        for group in groups:
            value = group.values[i]
            if value is None or not str(value).strip() or value == c.no_value_marker:
                empty += group.number
                continue
            kind = str(value).lower() if c.type.lower() == "boolean" else str(value)
            registered[kind] += group.number
            named[kind] += group.number if NAMED in group.values[len(columns) :] else 0
            called[kind] = group.names[i] or ""
        most = sorted(registered.items(), key=lambda held: (-held[1], held[0]))
        kinds = tuple(Kind(v, n, named[v], called[v]) for v, n in most)
        apart = Kinds(c.name, kinds, empty)
        if 2 * len(kinds) <= registered.total() and 0 < len(apart.never) < len(kinds):
            found.append(apart)
    return found


def request(
    snapshot: KnowledgeSnapshot,
    roster: BoundRoster,
    question: str,
    told: Sequence[Mapping[str, Any]],
    by: Sequence[str],
    columns: Sequence[str],
    apart: Sequence[Kinds],
    model_id: str,
) -> dict[str, Any]:
    """The model request reading which of the kinds never named a table is no table of."""
    register = roster.table.knowledge
    known = {c.name: c for c in register.columns}

    def said(k: Kinds, kind: Kind) -> dict[str, Any]:
        means = _means(snapshot, roster, k)[kind.value]
        seen = {"named": kind.named} if kind.named else {}
        named = {"means": means} if means != kind.value else {}
        return {"value": kind.value, **named, "registered": kind.registered, **seen}

    kinds = [
        {
            "number": number,
            "column": labelled(snapshot, register.id, k.column),
            **({"about": about} if (about := known[k.column].description) else {}),
            "named": [said(k, kind) for kind in k.kinds if kind.named],
            "never_named": [said(k, kind) for kind in k.never],
        }
        for number, k in enumerate(apart, 1)
    ]
    rules = [
        {"says": r.get("says", ""), "document": r.get("document", "")}
        for r in listing_rules(snapshot)
    ]
    asked = {
        "question": question,
        **({"told": list(told)} if told else {}),
        "by": list(by),
        "columns": list(columns),
        **({"rules": rules} if rules else {}),
        "register": {
            "table": table_label(snapshot, register.id),
            **({"about": register.description} if register.description else {}),
        },
        "records": [
            {"table": counted, "names_it_by": column}
            for counted, column in _references(snapshot, roster)
        ],
        "kinds": kinds,
    }
    fields = {
        "called": {"type": "string"},
        "column": {"type": "integer"},
        "left_out": {"type": "array", "items": {"type": "string"}},
    }
    tool = {
        "name": TOOL,
        "description": "Which kinds of registered things the table is no table of.",
        "inputSchema": {"json": {"type": "object", "properties": fields, "required": [*fields]}},
    }
    return dict(
        modelId=model_id,
        system=[{"text": system()}, BLOCK],
        messages=[{"role": "user", "content": [{"text": json.dumps(asked, ensure_ascii=False)}]}],
        toolConfig={"tools": [{"toolSpec": tool}], "toolChoice": {"tool": {"name": TOOL}}},
        inferenceConfig={"maxTokens": SHORT_ANSWER_TOKENS},
    )


def left_of(response: Mapping[str, Any], apart: Sequence[Kinds], words: str) -> Left | None:
    """What a model's answer leaves out: one call of the tool naming a column told of, kinds of
    it never named and nothing else, and a word of `words` that the things are called by. None is
    left out by anything else."""
    blocks = response.get("output", {}).get("message", {}).get("content", [])
    uses = [b["toolUse"] for b in blocks if isinstance(b, dict) and "toolUse" in b]
    given = uses[0].get("input") if len(uses) == 1 and uses[0].get("name") == TOOL else None
    if not isinstance(given, dict):
        return None
    number, values, called = given.get("column"), given.get("left_out"), given.get("called")
    if type(number) is not int or not 1 <= number <= len(apart):
        return None
    of = apart[number - 1]
    never = {k.value for k in of.never}
    if not isinstance(values, list) or not values:
        return None
    # A kind given as it was told of ({"value": ...}) is no word, and nothing else either.
    if not all(isinstance(v, str) and v in never for v in values):
        return None
    if not isinstance(called, str) or not letters(called) or letters(called) not in letters(words):
        return None
    left = tuple(k.value for k in of.never if k.value in values)
    return Left(of, left, called.strip())


def read_kinds(
    client: Any,
    model_id: str,
    question: str,
    told: Sequence[Mapping[str, Any]] | None,
    snapshot: KnowledgeSnapshot,
    roster: BoundRoster,
    by: Sequence[str],
    columns: Sequence[str],
    apart: Sequence[Kinds],
) -> tuple[Left | None, dict[str, int]]:
    """The kinds the table is no table of (left_of), and the tokens spent. None where the
    request fails: the answer stands as it was."""
    try:
        asked = request(snapshot, roster, question, told or (), by, columns, apart, model_id)
        response = converse_within(client, "kinds", **asked)
    except Exception as error:
        log.warning("roster_kinds.read_failed error=%s", type(error).__name__)
        return None, {}
    rules = [r.get("says", "") for r in listing_rules(snapshot)]
    words = json.dumps([question, *(told or ()), *by, *rules], ensure_ascii=False)
    left = left_of(response, apart, words)
    log.info(
        "roster_kinds.read columns=%d never=%d left=%d",
        len(apart),
        max(len(k.never) for k in apart),
        len(left.values) if left is not None else 0,
    )
    return left, tokens_of(response.get("usage", {}))


def of_its_kinds[Ready](
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    rows: QueryResult,
    roster: BoundRoster | None,
    *,
    measure: Callable[[QuerySpec], list[Group] | None],
    read: Callable[[BoundRoster, list[Kinds]], Left | None],
    compiled: Callable[[QuerySpec], Ready | None],
    run: Callable[[Ready], tuple[QueryResult, list[Note]] | None],
) -> Whole[Ready] | None:
    """The answer of `spec`, whose rows are `rows`, without the kinds of registered things it is
    no table of, None where it stands (module doc). `measure`: the groups of a measuring query,
    None where it did not run; `read`: which of the kinds never named are left out; `compiled`
    and `run` as whole_list.every_listed takes them."""
    if roster is None or not _looked_at(spec, rows.rows) or not _by_each(roster):
        return None
    if not (columns := kind_columns(snapshot, roster)):
        return None
    if (asked := measuring(roster, columns)) is None or (groups := measure(asked)) is None:
        return None
    if not (apart := told_apart(columns, groups)) or (left := read(roster, apart)) is None:
        return None
    without = _without(spec, Unlisted(column=left.of.column, values=[*left.values]))
    if (ready := compiled(without)) is None or (ran := run(ready)) is None:
        return None
    found, said = ran
    fewer = only_fewer(rows.rows, found.rows, spec)
    if not fewer:
        log.info("roster_kinds.not_applied rows=%d of=%d", len(found.rows), len(rows.rows))
        return None
    log.info("roster_kinds.applied rows=%d of=%d", len(found.rows), len(rows.rows))
    return Whole(without, ready, found, said, _said(snapshot, roster, left, fewer))


def only_fewer(
    before: Sequence[Sequence[Any]], after: Sequence[Sequence[Any]], spec: QuerySpec
) -> int:
    """How many fewer rows `after` holds than `before`, every other row and figure of `spec` the
    same and each one gone with nothing in it: 0 where it is otherwise. A figure added up in
    another order may differ past the digits a number has."""
    figures = len(spec.measures)

    def by(row: Sequence[Any]) -> tuple[Any, ...]:
        return tuple(row[:-figures])

    now = {by(row): row[-figures:] for row in after}
    if len(now) != len(after) or len({by(row) for row in before}) != len(before):
        return 0  # rows alike by all they are of: which is which is not known
    gone = 0
    for row in before:
        kept = now.pop(by(row), None)
        if kept is None:
            if not _nothing(row, spec):
                return 0
            gone += 1
        elif not all(map(_alike, row[-figures:], kept, strict=True)):
            return 0
    return gone if not now else 0


def _looked_at(spec: QuerySpec, rows: Sequence[Sequence[Any]]) -> bool:
    """Whether a table lists every one of its things, not the first of them alone, with more than
    a few that have nothing, and none left out of it yet."""
    listed = [d for d in spec.dimensions if d.fill and d.time_grain is None]
    first = spec.top is not None or spec.top_per_group is not None or spec.offset
    if not listed or first or not spec.measures or len(rows) > spec.limit:
        return False
    if any(d.unlisted is not None for d in listed):
        return False
    return sum(_nothing(row, spec) for row in rows) > FEW


def _by_each(roster: BoundRoster) -> bool:
    """Whether each row of the table is one registered thing, named by rows of another table: it is
    by the key of the table registering them, or by the name of each."""
    table = roster.table.knowledge
    if not roster.named_by or (key := own_key(table)) is None:
        return False
    one = {key, table.names.get(key), table.repeated_names.get(key)}
    one |= {names[0] for names in table.unique_sets if len(names) == 1}
    shown = [c for _, column, name in roster.keys for c in (column, name) if c is not None]
    return any(not c.via and c.name in one for c in shown)


def _without(spec: QuerySpec, left: Unlisted) -> QuerySpec:
    """`spec` with `left` out of the things its first breakdown that lists every one lists."""
    at = next(i for i, d in enumerate(spec.dimensions) if d.fill and d.time_grain is None)
    dimensions = [
        d.model_copy(update={"unlisted": left}) if i == at else d
        for i, d in enumerate(spec.dimensions)
    ]
    return spec.model_copy(update={"dimensions": dimensions})


def _said(snapshot: KnowledgeSnapshot, roster: BoundRoster, left: Left, n: int) -> Note:
    """What the word was read as, and which of the registered things were left out."""
    register = roster.table.id
    means = _means(snapshot, roster, left.of)

    def shown(values: Sequence[str]) -> str:
        return ", ".join(means[v] for v in values)

    kept = shown([k.value for k in left.of.kinds if k.value not in left.values])
    places = _references(snapshot, roster)
    return note(
        "roster.never_named",
        called=left.called,
        table=table_label(snapshot, register),
        column=labelled(snapshot, register, left.of.column),
        kinds=note("roster.or_empty", kinds=kept) if left.of.empty else kept,
        counted=", ".join(dict.fromkeys(table for table, _ in places)),
        reference=", ".join(dict.fromkeys(column for _, column in places)),
        n=n,
        left=shown(left.values),
    )


def _means(snapshot: KnowledgeSnapshot, roster: BoundRoster, of: Kinds) -> dict[str, str]:
    """What each kind of a column is called: where its list or its labels say, else as the table
    it refers to names it, else its own value."""
    table = roster.table.knowledge
    domain = next((c.code_domain for c in table.columns if c.name == of.column), None)
    listed = next((d.values for d in snapshot.code_domains if d.id == domain), {})
    labels = {**listed, **column_labels(snapshot, table.id, of.column)}
    return {k.value: labels.get(k.value) or k.called or k.value for k in of.kinds}


def _references(snapshot: KnowledgeSnapshot, roster: BoundRoster) -> list[tuple[str, str]]:
    """The tables whose rows name the registered things, and the column each names them by."""
    return [
        (table_label(snapshot, way[-1].child), labelled(snapshot, way[-1].child, own))
        for way in roster.named_by
        for own, _ in way[-1].pairs
    ]


def _nothing(row: Sequence[Any], spec: QuerySpec) -> bool:
    """Whether a row's own figures are all empty or 0: what is made of them, a place among the
    rows or a label, says nothing of its own."""
    figures = zip(row[-len(spec.measures) :], spec.measures, strict=True)
    own = [v for v, m in figures if m.derive is None and m.labels is None]
    return all(v is None or zero(v) for v in own)


def _alike(a: Any, b: Any) -> bool:
    if a == b:
        return True
    try:
        return math.isclose(float(a), float(b), rel_tol=1e-9)
    except TypeError, ValueError:
        return False
