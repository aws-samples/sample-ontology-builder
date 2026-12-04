"""The answer a follow-up builds on: the conversation's last answered turn, given to each
path as data, and what a path's SQL keeps of it.

A later turn of a conversation is read with the answer shown before it as its base: a
question that changes it (one more column, its rows narrowed, a figure added for "these")
is that answer with the change, not a question read from its own words alone (BIRD s2b:
19 follow-ups lost the first turn's columns, conditions, top N or sort, or were answered
by another path as a plain list).

Each path is sent the previous answer as it was written, beside the question
(`payload`): the QuerySpec's spec, Ontop's SPARQL, or the SQL that ran without the host's
display cap and window (`authored`), with the path's rule for editing it
(query/follow-up/<path>). The model records whether the question edits it, and the SQL
writer what of it it removes or replaces (`SqlEdit`); code checks that its SQL keeps the
rest (`unkept`): every condition of the previous SQL on a catalog column, its top N, its
first sort key, its columns by name. What it drops unlisted is sent back once, as SQL that
fails to run is.

The path that wrote the previous answer is asked first to edit it (`preferred`); the
QuerySpec path, shown SQL another path wrote, steps aside (FOLLOWS_ELSEWHERE) when its
model says the question edits that answer: it cannot hold SQL as its base, and read from
the question's words alone it answers another question.
"""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Literal

import sqlglot
from pydantic import BaseModel, Field
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.tokens import TokenType

from core.prompts import text
from core.query.path import Path
from core.query.spec import ROWS_SHOWN, QuerySpec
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


_previous: ContextVar[PreviousAnswer | None] = ContextVar("previous_answer", default=None)


@contextmanager
def following(previous: PreviousAnswer | None) -> Iterator[None]:
    """`previous`, the answer the question is read on, while it is answered; None: a
    question with no answer before it."""
    token = _previous.set(previous)
    try:
        yield
    finally:
        _previous.reset(token)


def previous_answer() -> PreviousAnswer | None:
    return _previous.get()


def payload(reader: Reader) -> dict[str, Any]:
    """What a model request says of the previous answer, beside the question: nothing for
    a question with none (its request as before). The QuerySpec writer reads its spec when
    the QuerySpec wrote it, Ontop's its SPARQL when Ontop did; else each reads the SQL."""
    previous = _previous.get()
    if previous is None:
        return {}
    said: dict[str, Any] = {"question": previous.question}
    if reader == "spec" and previous.spec is not None:
        said["spec"] = previous.spec.model_dump(
            mode="json", exclude_none=True, exclude_defaults=True
        )
    elif reader == "sparql" and previous.sparql.strip():
        said["sparql"] = previous.sparql
    else:
        said["sql"] = authored(previous.sql)
    if previous.columns:
        said["columns"] = list(previous.columns)
    said["rule"] = text(_RULES[reader])
    return {"previous_answer": said}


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
    previous: PreviousAnswer, sql: str, changed: Sequence[Change], catalog: set[str]
) -> list[str]:
    """What of `previous`'s SQL `sql`, written as an edit of it, no longer holds and
    `changed` does not list: a condition of its WHERE or HAVING on catalog columns
    (`catalog`, casefolded names) found nowhere in `sql` as written there, its columns
    and qualifiers aside; its top N (a LIMIT within the rows shown) nowhere in `sql`; its
    first sort key, when both sort by an output, another; an output column of its no
    output of `sql` names. Ontop's null tests are its translation's bindings, not
    conditions said. Empty: all kept, or either does not parse."""
    before, after = _parsed(authored(previous.sql)), _parsed(sql)
    if before is None or after is None:
        return []
    listed: dict[str, list[Change]] = {}
    for change in changed:
        listed.setdefault(change.part, []).append(change)
    lost: list[str] = []
    names = _outputs(after)
    if names is not None:
        dropped = {_bare(c.previous) for c in listed.get("columns", [])}
        lost += [
            f"column {name!r}"
            for name in previous.columns
            if name.casefold() not in names and name.casefold() not in dropped
        ]
    held = {_normal(node) for node in after.walk() if isinstance(node, exp.Condition)}
    touched = {
        word for c in listed.get("conditions", []) for word in _words(f"{c.previous} {c.now}")
    }
    for condition in _conditions(before, catalog, nulls=previous.engine != "ontop"):
        if _normal(condition) in held or _columns(condition) & touched:
            continue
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
    if first is not None and now is not None and first != now and not listed.get("order"):
        lost.append(f"ORDER BY {first[0]} {'DESC' if first[1] else 'ASC'}")
    return lost


def unkept_message(lost: list[str]) -> str:
    """What the SQL writer is told of what its edit dropped."""
    return (
        "This SQL edits previous_answer but no longer holds these parts of it, and `changed` "
        "does not list them: " + "; ".join(lost) + ". Keep each one as previous_answer holds "
        "it, or list it in `changed` when the question removes or replaces it."
    )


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


def _normal(node: exp.Expr) -> str:
    """A condition as written whatever its qualifiers, quoting, casts, parentheses and
    letter case, a number whatever its decimals."""

    def bare(n: exp.Expr) -> exp.Expr:
        if isinstance(n, (exp.Paren, exp.Cast, exp.TryCast)):
            return bare(n.this)
        if isinstance(n, exp.Column):
            return exp.column(n.name)
        if isinstance(n, exp.Literal) and not n.is_string:
            try:
                return exp.Literal.number(repr(float(n.this)))
            except ValueError:
                return n
        return n

    return node.copy().transform(bare).sql(dialect="trino").casefold()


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
        wanted = _normal(target)
        name = next(
            (
                s.alias_or_name
                for s in selects
                if _normal(s.this if isinstance(s, exp.Alias) else s) == wanted
            ),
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
