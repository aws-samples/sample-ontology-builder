"""The answer a follow-up builds on: the conversation's last answered turn, given to each
path as data, and what a path's SQL keeps of it.

A later turn of a conversation is read with the answer shown before it as its base: a
question that changes it (one more column, its rows narrowed, a figure added for "these")
is that answer with the change, not a question read from its own words alone (BIRD s2b:
19 follow-ups lost the first turn's columns, conditions, top N or sort, or were answered
by another path as a plain list).

Each path is sent the previous answer as it was written, beside the question
(`payload`): the QuerySpec's spec (its held definitions collapsed to their references),
Ontop's SPARQL, or the SQL that ran without the host's display cap and window
(`authored`), with the path's rule for editing it (query/follow-up/<path>). The model
records whether the question edits it, and the SQL and QuerySpec writers what of it they
remove or replace (`SqlEdit`; spec_edit.SpecEdit, whose spec is held to the rest by
structure there); code checks that the SQL keeps the rest (`unkept`): every condition of
the previous SQL on a catalog column, its top N, its first sort key, what it groups by, its
columns by name, a column's values joined into one text by the same characters, or
written as JSON or an array, still so (joined_text). A condition the edit adds holds at
every step that reads those rows (`unplaced`): a CTE or subquery ranking or limiting a
table's rows without it picks its top N from rows the condition does not keep (a restated
threshold applied after the CTE that ranked the series: other series ranked first). What
it drops unlisted, and what it adds too late, is sent back once and together, as SQL that
fails to run is.

The path that wrote the previous answer is asked first to edit it (`preferred`); the
QuerySpec path, shown SQL another path wrote, steps aside (FOLLOWS_ELSEWHERE) when its
model says the question edits that answer: it cannot hold SQL as its base, and read from
the question's words alone it answers another question. The path it leaves the question to
can ask the person nothing, so its model asks first what the edit leaves open (BIRD-Interact
lite, 2026-12-28: 48 follow-ups were left so with nothing asked, and 30 of them were wrong).

A request after that answer that got none (it was refused, or its run failed) is given beside
it with a rule of its own (`UnansweredRequest`): the question may go on from either, and its
reader says which. What the person said in it counts as said.
"""

import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Literal

import sqlglot
from pydantic import BaseModel, Field
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import Scope, traverse_scope
from sqlglot.tokens import TokenType

from core.knowledge.model import KnowledgeSnapshot
from core.prompts import text
from core.query.exact_numbers import as_told
from core.query.explored import Premise
from core.query.joined_text import in_sql as joined_in
from core.query.notes import Note, note
from core.query.path import Path
from core.query.shown_values import headers_beside
from core.query.spec import ROWS_SHOWN, QuerySpec
from core.query.sql_reads import _origin
from core.query.sql_same import Steps, Unique, grouped_by, normal, physical_name, plain
from core.sqltree import uncut

# The QuerySpec path's fall-through for a follow-up editing an answer another path wrote.
FOLLOWS_ELSEWHERE = "follow_up.edited_elsewhere"
FOLLOWS_ELSEWHERE_REASON = (
    "앞 답을 고치는 질문이고, 앞 답은 다른 경로({engine})가 썼습니다: 그 경로가 고칩니다."
)

type Reader = Literal["spec", "sql", "sparql", "review"]
# Each reader's rule for reading the previous answer.
_RULES: dict[str, str] = {
    "spec": "query/follow-up/spec",
    "sql": "query/follow-up/sql",
    "sparql": "query/follow-up/sparql",
    "review": "query/follow-up/review",
}


@dataclass(frozen=True)
class PreviousAnswer:
    """The last answer shown in the conversation before the question: what it asked, the
    path that wrote it, the SQL that ran, its output columns, and as that path wrote it
    (the spec of a QuerySpec answer, the SPARQL of an Ontop one), the tables it read."""

    question: str
    engine: str
    sql: str
    columns: tuple[str, ...] = ()
    spec: QuerySpec | None = None
    sparql: str = ""
    tables: frozenset[str] = frozenset()
    # Exact scalar dimension columns whose names were shown by the previous rendered answer.
    named_dimensions: frozenset[tuple[str, str, str]] = frozenset()
    # Visible user wording for display limits retained by a purely additive follow-up.
    display_words: tuple[str, ...] = ()
    # Visible instructions attached to this one answer, for an explicit row-only restriction.
    rank_words: tuple[str, ...] = ()
    # What its writer saw in the data (explored.Learned, as said), and what its SQL is right
    # only while the data keeps: checked again before an edit of it runs (direct.py).
    learned: tuple[str, ...] = ()
    rests_on: tuple[Premise, ...] = ()


@dataclass(frozen=True)
class UnansweredRequest:
    """The last request before the question where it got no answer (refused, or its run failed):
    what it asked, and each thing it was asked back with the reply."""

    question: str
    clarifications: tuple[tuple[str, str], ...]

    @property
    def said(self) -> list[str]:
        """The person's own words of it."""
        return [self.question, *(reply for _, reply in self.clarifications)]


# How a model reads that request where no answer was shown before it, and where one was: then a
# question may go on from either, and which is for its reader to say.
_NO_RESULT = (
    "This earlier request produced no result. If the current question extends it, retain its "
    "requested outputs and conditions except where the person changed them in their replies or "
    "the current question."
)
_NO_RESULT_SINCE = (
    "The person asked this after previous_answer and got no answer to it. That was the service's "
    "doing: the person took nothing back, and the current question follows this request. Where the "
    "current question leaves unsaid what it counts or of which rows, it goes on from here: keep "
    "what this request asked (its conditions, its period, its breakdown, its unit) beside what "
    "the current question changes, and where this request changed previous_answer, write both "
    "changes as one edit of that answer. That this request had no answer is no reason to leave a "
    "part of it out: what the data cannot give is refused again. Take nothing from it only where "
    "the current question says itself what it counts and can be read alone, or goes back to what "
    "previous_answer showed."
)


_unanswered: ContextVar[UnansweredRequest | None] = ContextVar("unanswered_request", default=None)
_previous: ContextVar[PreviousAnswer | None] = ContextVar("previous_answer", default=None)


@contextmanager
def following(
    previous: PreviousAnswer | None, *, unanswered: UnansweredRequest | None = None
) -> Iterator[None]:
    """Provide the last answer shown, and the request after it, or before any, that got none."""
    token = _previous.set(previous)
    request = _unanswered.set(unanswered)
    try:
        yield
    finally:
        _unanswered.reset(request)
        _previous.reset(token)


def unanswered_question() -> str:
    """The request with no answer that a question reads on from where none was shown before it."""
    request = _unanswered.get() if _previous.get() is None else None
    return request.question if request else ""


def unanswered_words() -> list[str]:
    """What the person said in the last request before this one, where it got no answer."""
    request = _unanswered.get()
    return request.said if request else []


def broken_down(previous: PreviousAnswer) -> bool:
    """Whether the answer shows a figure for each of several things: a question that asks one
    number of all of them ("how many of them are new?") was answered by each one's again, the
    breakdown kept as an edit keeps it, and no row said the number asked."""
    if previous.spec is not None:
        first = previous.spec.top
        return bool(previous.spec.dimensions and previous.spec.measures) and (
            first is None or first.n > 1
        )
    try:
        tree = sqlglot.parse_one(previous.sql, dialect="trino")
    except sqlglot.errors.SqlglotError:
        return False
    return any(s.args.get("group") is not None for s in tree.find_all(exp.Select))


def previous_answer() -> PreviousAnswer | None:
    return _previous.get()


def payload(
    reader: Reader, *, for_literals: bool = False, snapshot: KnowledgeSnapshot | None = None
) -> dict[str, Any]:
    """What a model request says of the previous answer, beside the question: nothing for
    a question with none (its request as before). The QuerySpec writer reads its spec when
    the QuerySpec wrote it, Ontop's its SPARQL when Ontop did; else each reads the SQL. And
    of the request after it that got no answer (_unanswered_payload).
    `snapshot`: whose default filters the spec shown is without (default_filter.without_placed)."""
    previous, since = _previous.get(), _unanswered_payload(for_literals)
    if previous is None:
        return since
    said: dict[str, Any] = {"question": previous.question}
    if reader == "spec" and previous.spec is not None:
        from core.query.default_filter import without_placed
        from core.query.plan.held import collapsed
        from core.query.repeated_rows import without_once
        from core.query.uncounted_rows import shown as counted_as_shown
        from core.query.whole_list import as_written
        from core.query.withheld_defaults import without

        # A held definition the code placed is shown as the reference written for it
        # (`{"definition": id}`): the writer keeps the id, never the numbers to edit.
        shown = counted_as_shown(without_once(snapshot, previous.spec))
        shown = without(shown) if snapshot is None else without_placed(snapshot, shown)
        said["spec"] = as_written(collapsed(shown)).model_dump(
            mode="json", exclude_none=True, exclude_defaults=True
        )
    elif reader == "sparql" and previous.sparql.strip():
        said["sparql"] = previous.sparql
    else:
        compiled = previous.engine == "queryspec"
        said["sql"] = authored(as_told(previous.sql) if compiled else previous.sql)
        if reader == "sql" and previous.rests_on:
            # The premises as said, never their checks: those run as the host holds them,
            # with row rules the writer is not told.
            said["looked"] = {
                "learned": list(previous.learned),
                "rests_on": [p.said for p in previous.rests_on],
                "rule": text("query/follow-up/looked"),
            }
    if previous.columns:
        said["columns"] = list(previous.columns)
    said["rule"] = text(_RULES[reader])
    if reader != "review" and broken_down(previous):
        said["broken_down"] = text("query/follow-up/broken-down")
    return {"previous_answer": said, **since}


def _unanswered_payload(for_literals: bool) -> dict[str, Any]:
    """What a model request says of the last request where it got no answer. The conversation's
    turns given beside it (history) hold those answered alone: without it, a condition the person
    added in one that was refused is in nothing the next is read with."""
    request = _unanswered.get()
    if request is None:
        return {}
    if for_literals:
        # A value in a clarifying question can be an alternative the reader declined.
        return {"previous_request": request.said}
    return {
        "previous_request": {
            "question": request.question,
            "clarifications": [
                {"question": asked, "reply": reply} for asked, reply in request.clarifications
            ],
            "rule": _NO_RESULT if _previous.get() is None else _NO_RESULT_SINCE,
        }
    }


def edits_elsewhere(edits: object) -> PreviousAnswer | None:
    """The previous answer when the QuerySpec writer says the question edits it (`edits`
    true) and another path wrote it: that path edits it. None otherwise."""
    previous = _previous.get()
    if edits is not True or previous is None or previous.spec is not None:
        return None
    return previous


EDITS_FIELD = {
    "type": "boolean",
    "description": (
        "previous_answer가 있을 때만: 질문이 그 답을 고치면(컬럼·수치 추가, 행 좁히기, 그 행들에 "
        "대한 계산, 한 부분 바꾸기) true, 새로운 것을 물으면 false"
    ),
}


class Change(BaseModel):
    # Read as said (a part named otherwise lists nothing the check reads): an answer is
    # never refused for its record of what it changed.
    part: str = Field(
        description="previous_answer에서 빼거나 바꾼 부분의 종류",
        json_schema_extra={"enum": ["columns", "conditions", "grouping", "order", "limit"]},
    )
    previous: str = Field(
        default="",
        description=(
            "previous_answer에 쓰인 그대로의 그것: 컬럼 이름, SQL의 조건식, ORDER BY 키, LIMIT"
        ),
    )
    now: str = Field(default="", description="이 SQL에서 대신 쓴 것. 뺐으면 빈 문자열")


class SqlEdit(BaseModel):
    edits_previous: bool = Field(default=False, description=EDITS_FIELD["description"])
    changed: list[Change] = Field(
        default=[],
        description=(
            "edits_previous가 true일 때 previous_answer에서 빼거나 바꾼 것마다 하나씩. "
            "더하기만 한 것은 적지 않습니다"
        ),
    )


def with_edit_fields(tool: dict[str, Any], edit: type[BaseModel] | None = None) -> dict[str, Any]:
    """A tool (its toolSpec) with the follow-up's fields, when there is a previous answer:
    `edit`'s fields (SqlEdit), else edits_previous alone; as it was otherwise. A copy: the
    tool given is not changed."""
    if _previous.get() is None:
        return tool
    spec = tool["toolSpec"]
    schema = dict(spec["inputSchema"]["json"])
    if edit is None:
        schema["properties"] = {**schema.get("properties", {}), "edits_previous": EDITS_FIELD}
    else:
        fields = edit.model_json_schema()
        schema["properties"] = {**schema.get("properties", {}), **fields["properties"]}
        if fields.get("$defs"):
            schema["$defs"] = {**schema.get("$defs", {}), **fields["$defs"]}
    return {"toolSpec": {**spec, "inputSchema": {"json": schema}}}


def preferred(paths: Sequence[Path]) -> list[Path]:
    """The paths in their order, the one that wrote the previous answer first: it edits
    what it wrote (Ontop its SPARQL, the model its SQL)."""
    previous = _previous.get()
    if previous is None:
        return list(paths)
    return sorted(paths, key=lambda p: p.engine != previous.engine)


def authored(sql: str) -> str:
    """`sql` as its path wrote it: the host's display window (sqltree.cut_first) and cap
    (a LIMIT past the rows shown) taken off. As given when it does not parse."""
    query = _parsed(sql)
    if query is None:
        return sql
    query = uncut(query) or query
    limit = _count(query.args.get("limit"))
    if limit is not None and limit > ROWS_SHOWN:
        query.set("limit", None)
    return query.sql(dialect="trino", pretty=True)


def unkept(
    previous: PreviousAnswer,
    sql: str,
    changed: Sequence[Change],
    catalog: set[str],
    unique: Unique | None = None,
) -> list[str]:
    """What of `previous`'s SQL `sql`, written as an edit of it, no longer holds and
    `changed` does not list: a condition of its WHERE or HAVING on catalog columns
    (`catalog`, casefolded names) found nowhere in `sql`, as written there or read through
    the steps computing its columns (sql_same); its top N (a LIMIT within the rows shown)
    nowhere in `sql`; its first sort key, when both sort by an output and that one is still
    shown, another; what a SELECT of it groups by on catalog columns (a position read as
    the output it names) that no SELECT of `sql` groups by (_ungrouped: `unique`, the
    column sets counted to hold one value a row of a table); an output column of its that
    no output of `sql` shows (_unshown), or one of its values joined into one text by a
    separator (or written as JSON or an array) that `sql` writes otherwise under its name
    (`_shown_otherwise`). Ontop's null tests are its translation's bindings, not conditions
    said. Empty: all kept, or either does not parse."""
    before, after = _parsed(authored(previous.sql)), _parsed(sql)
    if before is None or after is None:
        return []
    listed: dict[str, list[Change]] = {}
    for change in changed:
        listed.setdefault(change.part, []).append(change)
    lost: list[str] = []
    names = _outputs(after)
    shown = _shown(previous, before)
    steps = Steps.of(after)
    if names is not None:
        dropped = _named(previous.columns, listed.get("columns", []))
        replaced = bool(listed.get("columns"))
        lost += _unshown(before, after, steps, shown, dropped, replaced=replaced)
        lost += _shown_otherwise(previous, sql, dropped)
    held = {normal(node) for node in after.walk() if isinstance(node, exp.Condition)}
    touched = {
        word for c in listed.get("conditions", []) for word in _words(f"{c.previous} {c.now}")
    }
    through: set[str] | None = None
    for condition in _conditions(before, catalog, nulls=previous.engine != "ontop"):
        said = normal(condition)
        if said in held or _columns(condition) & touched:
            continue
        if through is None:
            through = set(steps.conditions())
        if said not in through:
            lost.append(f"condition {condition.sql(dialect='trino')}")
    top = _count(before.args.get("limit"))
    if (
        top is not None
        and top <= ROWS_SHOWN
        and not listed.get("limit")
        and top not in {_count(n) for n in after.find_all(exp.Limit, exp.Fetch)}
    ):
        lost.append(f"LIMIT {top}")
    first, now = _first_key(before), _first_key(after)
    if first is not None and now is not None and not listed.get("order"):
        # As it was shown (a QuerySpec's m0 is "Total"): a column the edit says it dropped
        # or replaced takes its order with it.
        by = shown.get(first[0], first[0])
        given_up = by.casefold() not in (names or {by.casefold()}) and f"column {by!r}" not in lost
        if (by.casefold(), first[1]) != now and not given_up:
            lost.append(f"ORDER BY {first[0]} {'DESC' if first[1] else 'ASC'}")
    if not listed.get("grouping"):
        lost += [f"GROUP BY {said}" for said in _ungrouped(before, steps, catalog, unique or {})]
    return lost


def _shown(previous: PreviousAnswer, before: exp.Query) -> dict[str, str]:
    """The previous SQL's outputs that were shown (their names in it, casefolded) and the
    name each was shown under: its own; a QuerySpec's, its label (d0, m1: the spec's
    dimensions and measures, with a code's name and which identifier it is beside it), or,
    no spec kept, the name at its place where every output was shown. A column the host
    added beside them (a code's name read from the knowledge) is none of them."""
    own = [s.alias_or_name.casefold() for s in before.selects]
    columns = {c.casefold(): c for c in previous.columns}
    if previous.engine != "queryspec":
        return {name: columns[name] for name in own if name in columns}
    if previous.spec is None:
        shown = previous.columns
        return dict(zip(own, shown, strict=True)) if len(own) == len(shown) else {}
    labels = {f"m{i}": (m.label,) for i, m in enumerate(previous.spec.measures)}
    for i, dimension in enumerate(previous.spec.dimensions):
        labels[f"d{i}"] = (dimension.label,)
        labels[f"d{i}_name"] = headers_beside("name", dimension.label)
        labels[f"d{i}_kind"] = headers_beside("identifier", dimension.label)
    return {
        name: columns[label.casefold()]
        for name in own
        for label in labels.get(name, ())
        if label.casefold() in columns
    }


def _named(columns: Iterable[str], changes: Sequence[Change]) -> set[str]:
    """The columns (casefolded) `changes` name as previous_answer's: one an item, or
    several in one ("Month, Total, Rank"); a longer name before one it holds."""
    found: set[str] = set()
    longest = sorted({c.casefold() for c in columns if c.strip()}, key=len, reverse=True)
    for change in changes:
        said = change.previous.casefold()
        for name in longest:
            said, times = re.subn(rf"(?<!\w){re.escape(name)}(?!\w)", " ", said)
            if times:
                found.add(name)
    return found


def _unshown(
    before: exp.Query,
    after: exp.Query,
    steps: Steps,
    shown: Mapping[str, str],
    dropped: set[str],
    *,
    replaced: bool,
) -> list[str]:
    """Each column the previous SQL showed (`shown`) that `after` does not: by its name,
    or, of the same figure, under another. None where the edit says it changed the columns
    (`replaced`) and keeps not one of them: the question asked for another table, whose
    columns are its own; the previous SQL's own names for them (d0, m0) are still them."""
    names = _outputs(after) or set()
    known = {*shown, *(name.casefold() for name in shown.values())}
    if replaced and not names & known:
        return []
    lost = [
        (own, name)
        for own, name in shown.items()
        if name.casefold() not in names and name.casefold() not in dropped
    ]
    if not lost:
        return []
    others = {
        said
        for output in after.selects
        if output.alias_or_name.casefold() not in known
        for said in steps.output(output)
    }
    written = {s.alias_or_name.casefold(): s for s in before.selects}
    was = Steps.of(before)
    return [f"column {name!r}" for own, name in lost if not others & set(was.output(written[own]))]


def _ungrouped(before: exp.Query, steps: Steps, catalog: set[str], unique: Unique) -> Iterator[str]:
    """What a SELECT of `before` groups by on catalog columns that no level of the edit
    makes one row of each of: by the same GROUP BY or SELECT DISTINCT, as written or read
    through its steps, or, grouped by a table's own key (each group one row of it), by
    reading that table's rows once each."""
    held = steps.groupings()
    said: set[str] = set()
    for select in before.find_all(exp.Select):
        if select.args.get("group") is None:
            continue
        keys = [k for k in grouped_by(select) if (c := _columns(k)) and c <= catalog]
        lost = [k for k in keys if normal(k) not in held]
        if not lost or _one_row_a_group(select, keys, steps, held, unique):
            continue
        for key in lost:
            if (written := key.sql(dialect="trino")) not in said:
                said.add(written)
                yield written


def _one_row_a_group(
    select: exp.Select, keys: list[exp.Expr], steps: Steps, held: set[str], unique: Unique
) -> bool:
    """Whether `select`'s groups are each one row of a table it reads, by a key of it among
    `keys`, and the edit (`steps`) keeps them so: grouped by that key too (`held`), or
    reading the table's rows once each (sql_same.one_row_each)."""
    tables = {t.alias_or_name: physical_name(t) for t in select.find_all(exp.Table)}
    by: dict[str, set[str]] = {}
    for key in map(plain, keys):
        if isinstance(key, exp.Column) and key.table in tables:
            by.setdefault(tables[key.table], set()).add(key.name.lower())
    for table, columns in by.items():
        for key in unique.get(table, ()):
            if key <= columns and (key <= held or steps.once(table, unique)):
                return True
    return False


def _shown_otherwise(previous: PreviousAnswer, sql: str, dropped: set[str]) -> list[str]:
    """Each output column of `previous` whose values its SQL joins into one text by a
    separator, or writes as JSON or an array, that `sql` writes otherwise under the same
    name (joined_text.in_sql: by other characters, as JSON for joined text, as joined
    text for JSON), unless `changed` lists it (`dropped`): a follow-up keeps the form the
    person saw (2026-12-10, museum_6). Its separator is kept as the characters the
    previous SQL wrote, exactly: a stored answer keeps no record of whether the person
    fixed them or named a mark alone (the record asked_outputs.joins_as_asked reads is
    the writer's, never stored), so the characters they saw are held, as spec_edit holds
    a list measure's separator; other characters are the edit's to list in `changed`. A
    column either SQL does not tell is not read; JSON and an array are not told apart here
    (asked_outputs holds an output to its form)."""
    before, after = joined_in(authored(previous.sql)), joined_in(sql)
    lost: list[str] = []
    for name in previous.columns:
        key = name.casefold()
        if key in dropped or key not in before or key not in after:
            continue
        was = before[key]
        if was == after[key]:
            continue
        said = f"as text joined by {was!r}" if was is not None else "as JSON or an array"
        lost.append(f"{name!r} {said}")
    return lost


def unkept_message(lost: list[str]) -> str:
    """What the SQL writer is told of what its edit dropped."""
    return (
        "This SQL edits previous_answer but no longer holds these parts of it, and `changed` "
        "does not list them: " + "; ".join(lost) + ". Keep each one as previous_answer holds "
        "it, or list it in `changed` when the question removes or replaces it."
    )


@dataclass(frozen=True)
class Late:
    """A condition an edit adds (its SQL), the table whose rows it keeps, and the step that
    ranks or limits those rows without it."""

    condition: str
    table: str
    step: str

    def said(self) -> str:
        return (
            f"{self.condition} (rows of {self.table}) is not held in {self.step}, which ranks "
            "or limits those rows"
        )


def unplaced(previous: PreviousAnswer, sql: str, tables: Mapping[str, Iterable[str]]) -> list[str]:
    """What the writer is told of each of late_conditions'."""
    return [late.said() for late in late_conditions(previous, sql, tables)]


def late_conditions(
    previous: PreviousAnswer, sql: str, tables: Mapping[str, Iterable[str]]
) -> list[Late]:
    """The conditions `sql`, written as an edit of `previous`'s SQL, adds on one table's
    rows (each column bound to the table column it reads, over `tables`: database.table
    to its columns) that another step of `sql` reading that table's rows ranks or limits
    them without (a LIMIT, or a window ordered over them), where neither that step nor
    what it selects from keeps them by those columns: its top N are then of rows the
    condition does not keep. A condition `previous` holds already is where that answer
    put it, not the edit's; one on an aggregate, a window or a subquery keeps no rows.
    Empty: none, or a name sqlglot cannot bind."""
    before, after = _parsed(authored(previous.sql)), _parsed(sql)
    if before is None or after is None:
        return []
    schema: dict[str, dict[str, dict[str, str]]] = {}
    for physical, columns in tables.items():
        database, _, name = physical.lower().partition(".")
        schema.setdefault(database, {})[name] = {c.lower(): "VARCHAR" for c in columns}
    try:
        bound = qualify(
            after.copy(),
            schema=schema,
            dialect="trino",
            validate_qualify_columns=False,
            quote_identifiers=False,
            identify=False,
        )
        levels = [s for s in traverse_scope(bound) if isinstance(s.expression, exp.Select)]
    except SqlglotError, KeyError, ValueError:
        return []
    known = {physical.lower(): physical.lower() for physical in tables}
    held = {normal(node) for node in before.walk() if isinstance(node, exp.Condition)}
    found: list[Late] = []
    for level in levels:
        for condition in _row_conditions(level.expression):
            if normal(condition) in held:
                continue
            origins = {_origin(level, c, known) for c in condition.find_all(exp.Column)}
            read = {o.rsplit(".", 1)[0] for o in origins if o is not None}
            if None in origins or len(read) != 1:
                continue
            [table] = read
            for other in levels:
                if (
                    other is level
                    or not _ranks(other.expression)
                    or not any(
                        isinstance(s, exp.Table) and f"{s.db}.{s.name}".lower() == table
                        for s in other.sources.values()
                    )
                    or origins <= _kept_by(other, known)
                ):
                    continue
                said = Late(condition.sql(dialect="trino"), table, _step(other))
                if said not in found:
                    found.append(said)
    return found


def sent_notes(lost: Sequence[str], late: Sequence[Late]) -> list[Note]:
    """The answer's notes of what an edit's first SQL was sent back for: each part of the
    previous answer it dropped (unkept's, its kind's word aside: a condition's SQL, a
    column's name, a LIMIT, ORDER BY or GROUP BY as written), and each condition it added
    after a step ranking the rows."""
    parts = [
        part.removeprefix("column ").strip("'\"")
        if part.startswith("column ")
        else part.removeprefix("condition ")
        for part in lost
    ]
    return [
        *(note("sent_back.unkept", part=part) for part in parts),
        *(note("sent_back.unplaced", condition=x.condition, table=x.table) for x in late),
    ]


def unplaced_message(late: list[str]) -> str:
    """What the SQL writer is told of a condition its edit adds after the rows are ranked."""
    return (
        "This SQL edits previous_answer and adds conditions that hold only after a step "
        "that reads the same rows without them: " + "; ".join(late) + ". A condition the "
        "question states holds at every step that reads those rows: put it in that step's "
        "WHERE too, so what it ranks or limits is of the rows the condition keeps."
    )


def _row_conditions(select: exp.Select) -> Iterator[exp.Expr]:
    """The conditions a SELECT's WHERE and HAVING keep its rows by, each on columns and
    none on an aggregate, a window or a subquery."""
    for key in ("where", "having"):
        clause = select.args.get(key)
        if clause is None:
            continue
        for condition in _conjuncts(clause.this):
            if condition.find(exp.Column) is None or condition.find(
                exp.AggFunc, exp.Window, exp.Subquery, exp.Select
            ):
                continue
            yield condition


def _ranks(select: exp.Select) -> bool:
    """Whether a SELECT keeps its first rows (LIMIT, FETCH) or orders them in a window."""
    if select.args.get("limit") is not None:
        return True
    return any(
        window.args.get("order") is not None and window.parent_select is select
        for window in select.find_all(exp.Window)
    )


def _kept_by(level: Scope, known: dict[str, str]) -> set[str]:
    """The table columns (database.table.column) a level keeps its rows by: in its WHERE,
    HAVING, QUALIFY and joins' ON, and in those of what it selects from and its
    subqueries."""
    kept: set[str] = set()
    seen: set[int] = set()
    todo = [level]
    while todo:
        at = todo.pop()
        if id(at) in seen:
            continue
        seen.add(id(at))
        todo += [s for s in at.sources.values() if isinstance(s, Scope)]
        todo += at.subquery_scopes
        select = at.expression
        if not isinstance(select, exp.Select):
            continue
        clauses = [select.args.get(k) for k in ("where", "having", "qualify")]
        clauses += [j.args.get("on") for j in select.args.get("joins") or []]
        for clause in (c for c in clauses if c is not None):
            for column in clause.find_all(exp.Column):
                if (origin := _origin(at, column, known)) is not None:
                    kept.add(origin)
    return kept


def _step(level: Scope) -> str:
    parent = level.expression.parent
    if level.is_cte and isinstance(parent, exp.CTE):
        return f"the CTE {parent.alias}"
    if level.is_derived_table and isinstance(parent, exp.Subquery) and parent.alias:
        return f"the subquery {parent.alias}"
    return "the outer SELECT" if level.is_root else "a subquery"


def _parsed(sql: str) -> exp.Query | None:
    try:
        statements = [s for s in sqlglot.parse(sql, dialect="trino") if s is not None]
    except SqlglotError:
        return None
    if len(statements) != 1 or not isinstance(statements[0], exp.Query):
        return None
    return statements[0]


def _count(limit: exp.Expr | None) -> int | None:
    if limit is None:
        return None
    count = limit.args.get("count") if isinstance(limit, exp.Fetch) else limit.expression
    return int(count.this) if isinstance(count, exp.Literal) and count.is_int else None


def _outputs(query: exp.Query) -> set[str] | None:
    """The names of the query's outputs, casefolded; None when one is a star."""
    if any(item.is_star for item in query.selects):
        return None
    return {item.alias_or_name.casefold() for item in query.selects}


def _conditions(query: exp.Query, catalog: set[str], *, nulls: bool) -> Iterator[exp.Expr]:
    for select in query.find_all(exp.Select):
        for key in ("where", "having", "qualify"):
            clause = select.args.get(key)
            if clause is None:
                continue
            for condition in _conjuncts(clause.this):
                columns = _columns(condition)
                if not columns or not columns <= catalog:
                    continue
                if not nulls and _null_test(condition):
                    continue
                yield condition


def _conjuncts(node: exp.Expr) -> Iterator[exp.Expr]:
    if isinstance(node, exp.Paren):
        yield from _conjuncts(node.this)
    elif isinstance(node, exp.And):
        yield from _conjuncts(node.left)
        yield from _conjuncts(node.right)
    else:
        yield node


def _null_test(condition: exp.Expr) -> bool:
    inner = condition.this if isinstance(condition, exp.Not) else condition
    return isinstance(inner, exp.Is) and isinstance(inner.expression, exp.Null)


def _columns(node: exp.Expr) -> set[str]:
    return {c.name.casefold() for c in node.find_all(exp.Column)}


def _first_key(query: exp.Query) -> tuple[str, bool] | None:
    """The output the query's ORDER BY sorts by first, and whether descending; None: no
    ORDER BY, or its first key is no output."""
    order = query.args.get("order")
    if order is None or not order.expressions:
        return None
    key = order.expressions[0]
    target = key.this
    selects = query.selects
    name: str | None = None
    if isinstance(target, exp.Literal) and target.is_int and 0 < int(target.this) <= len(selects):
        name = selects[int(target.this) - 1].alias_or_name
    elif (
        isinstance(target, exp.Column)
        and not target.table
        and target.name.casefold() in {s.alias_or_name.casefold() for s in selects}
    ):
        name = target.name
    if name is None:
        wanted = normal(target)
        name = next(
            (s.alias_or_name for s in selects if normal(s) == wanted),
            None,
        )
    return (name.casefold(), bool(key.args.get("desc"))) if name else None


def _bare(said: str) -> str:
    return said.strip().strip('"`').casefold()


def _words(said: str) -> set[str]:
    """The names a model's text of SQL holds (identifiers, as the tokenizer reads them)."""
    try:
        tokens = sqlglot.tokenize(said, dialect="trino")
    except SqlglotError:
        return set()
    named = {TokenType.VAR, TokenType.IDENTIFIER}
    return {t.text.casefold() for t in tokens if t.token_type in named}
