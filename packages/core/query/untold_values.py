"""The values a written query keeps rows by that nothing it was given asks for.

A condition on a value ("intcheck = 'Passed'") is the question's when the question, a
person's answer to a question asked back (a term of the conversation), a term or a
metric's definition, or the code's own scope (the question's periods, its family) says
that value; or when the value's label, as the knowledge holds it, is what the question
says. So is one a document's statement the writer was given says of that column: its list of
the column's codes, the state it leaves out (document_statements). A value read from the
catalog's examples of a column alone (its `values`) is no one's condition: kept, it leaves
out rows nobody left out (2026-12-04: a high-risk list missing three of its top five to a
check no one asked about). Read as structure: the
values the query compares a column with (or a field of its JSON text, read as a column
of its own), each traced to those texts by its own letters, never by the words around it.
A field's samples, as a column's examples, say no value by themselves.

Every path that writes its own conditions is read so, each by its own form: the SPARQL's
FILTERs and triples, the SQL's WHERE, HAVING and join conditions (sqlglot), a QuerySpec's
conditions (its own, its measures', its row sets'). What the code placed itself (a
concept a person defined, query/defined_concepts.py) is the definition's, not read. One
notion of what was given (`Given`) serves them all, and the conditions read here are what
restricting_words holds a question's restricting words to.
"""

import json
import re
from collections.abc import Callable, Iterable, Iterator, Mapping
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING, Any

import sqlglot
from pydantic import BaseModel
from rdflib import Literal, URIRef, Variable
from rdflib.namespace import XSD
from rdflib.plugins.sparql.parserutils import CompValue
from sqlglot import exp

from core.knowledge.date_parts import part_column, part_of
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.knowledge.rdf import column_property
from core.knowledge.sql import is_time
from core.query.document_statements import (
    Statement,
    gives_number,
    gives_value,
    said,
    said_any,
    statements,
)
from core.query.notes import Note, note
from core.query.restricting_words import ASK_UNDEFINED
from core.query.text_match import said_not

if TYPE_CHECKING:
    from core.query.spec import Dimension, Measure, QuerySpec

# The comparisons that keep rows by a value as it is written (a range, a pattern or a
# function of it is not read here).
_KEEPS = {"=", "!=", "IN", "NOT IN"}
# How what is sent back begins (a writer's loop tells its own send-back by it).
UNTOLD_SAID = "질문, 사용자가 알려 준 답, 용어나 지표의 정의 어디에도 없는 값으로 행을 거릅니다:"
# Said last to a writer that writes the whole of a query again for a condition it is told of:
# written anew, it lost what no one had pointed at (a day the rows were kept by, the things with
# no row), and a right reading was spoiled by its correction (2026-12-27).
REST_KEPT = "가리키지 않은 조건, 기간, 묶음(fill 포함), 수치는 이 spec에 쓴 그대로 두세요."


# Who added a term, when and where: no word of its definition. Read for its digits, the minute
# a term was added let a cut-off day the writer made up pass as given (2026-12-23).
_KEPT_BY = {"source", "added_by", "added_at", "meaning_id"}


def _told(snapshot: KnowledgeSnapshot, question: str, told: Iterable[str]) -> list[str]:
    """Everything a value of a condition may be said by: the question, the terms (the
    conversation's answers among them), the metrics' definitions, the source context and
    what the code put beside the question (its periods, its family's values)."""
    from core.query.grounding import catalog_context

    return [
        question,
        *told,
        *(
            json.dumps(t.model_dump(mode="json", exclude=_KEPT_BY), ensure_ascii=False)
            for t in snapshot.terms
        ),
        *(
            json.dumps([f.model_dump(mode="json") for f in m.filters], ensure_ascii=False)
            for m in snapshot.metrics
        ),
        json.dumps(catalog_context(snapshot), ensure_ascii=False, default=str),
    ]


@dataclass(frozen=True)
class Given:
    """What a written query was given (_told), read once: what its values may be said by."""

    question: str
    texts: tuple[str, ...]
    # The documents' statements its writer was given (document_statements).
    rules: tuple[Statement, ...] = ()
    _numbers: frozenset[float] = field(default=frozenset(), repr=False)
    # Each code dictionary's names of its codes (CodeDomain.values), by its id.
    _names: dict[str, dict[str, str]] = field(default_factory=dict, repr=False)
    # The knowledge it was given, and which of its columns another column names.
    _snapshot: KnowledgeSnapshot | None = field(default=None, repr=False, compare=False)
    _named: dict[tuple[str, str], bool] = field(default_factory=dict, repr=False, compare=False)

    def named(self, table: TableKnowledge, column: ColumnKnowledge) -> bool:
        """Whether another column names each value of `column` (its table's names, a
        table it joins to, its code list's label column): a value of it is the named
        thing's code, checked against the name by code_values, never by its letters."""
        from core.query.code_values import named_code

        key = (table.id, column.name)
        if key not in self._named:
            # A field of a JSON column (sql_conditions) is no column another one names.
            own = self._snapshot is not None and any(
                c.name == column.name
                for t in self._snapshot.tables
                if t.id == table.id
                for c in t.columns
            )
            known = own and self._snapshot is not None and named_code(self._snapshot, *key)
            self._named[key] = known
        return self._named[key]

    def says(
        self, column: ColumnKnowledge, value: str, table: TableKnowledge | None = None
    ) -> bool:
        """Whether a text value of `column` (of `table`) is said: by its letters, or by its
        label (its own, or its code dictionary's name of it), in the question or in a
        document's statement about it (document_statements)."""
        if said(value, self.texts):
            return True
        label = column.value_labels.get(value)
        called = [label.display, label.meaning] if label is not None else []
        called.append(self._names.get(column.code_domain or "", {}).get(value, ""))
        return said_any(called, self.question) or any(
            gives_value(statement, column, value, called, table) for statement in self.rules
        )

    def says_number(
        self, value: str, words: str = "", columns: Iterable[ColumnKnowledge] = ()
    ) -> bool:
        """Whether every number `value` writes is one a given text writes (told_parts'
        reading of a number: digits, a decimal part, thousands grouped), a document's
        statement one of what the question's `words` mean or of the `columns` it is compared
        with."""
        from core.query.told_parts import numbers

        read = tuple(columns)
        return all(
            n in self._numbers or any(gives_number(s, n, words, read) for s in self.rules)
            for n in numbers(value)
        )

    def quotes(self, words: str) -> bool:
        """Whether `words` are written in a given text as a whole (the question's, a
        person's reply's; never a document's statement, which is not the question's)."""
        return bool(words.strip()) and said(words, self.texts)


def given(snapshot: KnowledgeSnapshot, question: str, told: Iterable[str] = ()) -> Given:
    """What a query written for `question` was given: the question, `told` (what the code
    put beside it, the conversation's answers), the terms, the metrics' definitions, the
    source context and the documents' statements."""
    from core.query.told_parts import numbers

    texts = tuple(_told(snapshot, question, told))
    names = {d.id: d.values for d in snapshot.code_domains if d.values}
    written = frozenset(n for t in texts for n in numbers(t))
    return Given(question, texts, statements(snapshot), written, names, snapshot)


# Catalog columns a condition reads, each with its table.
type _Columns = tuple[tuple[TableKnowledge, ColumnKnowledge], ...]


@dataclass(frozen=True)
class Kept:
    """A condition a written query keeps rows by: the catalog columns it reads (one each
    of the tables it could be, a name the query does not tie to one), whether it compares
    a column itself (not a value computed of it), how (=, !=, IN, NOT IN, <, BETWEEN,
    LIKE...), and the literals it compares with: texts and numbers, as written."""

    columns: _Columns
    direct: bool
    op: str
    texts: tuple[str, ...] = ()
    numbers: tuple[str, ...] = ()
    # Of a condition that is a metric's own, and none its writer wrote: what that metric is
    # called. And whether it is the period the question counts by, on the column it is read on.
    called: tuple[str, ...] = ()
    period: bool = False


def untold_in(given: Given, kept: Iterable[Kept]) -> list[str]:
    """Each text value a column itself is kept by (=, !=, IN, NOT IN) that nothing given
    says, as `table.column = 'value'`, in the order written. A column that keeps the
    partitions or the time is not read (a period is its own check's), nor one another
    column names (a code read by its name: code_values checks it against the name)."""
    said: list[str] = []
    for k in kept:
        if not k.direct or k.op not in _KEEPS:
            continue
        columns = [
            (t, c)
            for t, c in k.columns
            if not c.partition_key and not is_time(c) and not given.named(t, c)
        ]
        if not columns:
            continue
        for value in k.texts:
            if any(given.says(c, value, t) for t, c in columns):
                continue
            table, column = columns[0]
            written = f"{table.name}.{column.name} = '{value}'"
            if written not in said:
                said.append(written)
    return said


# ---- SPARQL


def _filters(algebra: Any) -> Iterator[CompValue]:
    """The comparisons of every FILTER (HAVING too) of the algebra. One written straight into an
    OPTIONAL is no node of its own: the algebra keeps it as what the OPTIONAL is joined by."""
    from core.query.sparql import _nodes

    for node in _nodes(algebra):
        if node.name in ("Filter", "LeftJoin"):
            yield from (n for n in _nodes(node["expr"]) if n.name == "RelationalExpression")


def _literals(values: list[Any]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The texts and the numbers among SPARQL terms."""
    literals = [v for v in values if isinstance(v, Literal)]
    texts = tuple(str(v) for v in literals if v.datatype in (None, XSD.string))
    numbers = tuple(str(v) for v in literals if v.datatype in _NUMERIC)
    return texts, numbers


_NUMERIC = {XSD.integer, XSD.decimal, XSD.double, XSD.float, XSD.int, XSD.long}
_FLIPPED = {"<": ">", ">": "<", "<=": ">=", ">=": "<="}


def sparql_conditions(snapshot: KnowledgeSnapshot, sparql: str) -> list[Kept]:
    """The conditions of the SPARQL: each triple whose object is a literal, and each
    comparison of a FILTER, read by the columns its variables are bound to; [] when it does
    not parse (its own check says so)."""
    from core.query.sparql import _nodes, _triple_patterns, _variables, parse

    try:
        algebra = parse(sparql).algebra
    except Exception:  # the parser raises several kinds; the parse check says it
        return []
    columns = {
        URIRef(str(column_property(snapshot, t.id, c.name))): (t, c)
        for t in snapshot.tables
        for c in t.columns
    }
    bound: dict[Variable, tuple[TableKnowledge, ColumnKnowledge]] = {}
    found: list[Kept] = []
    for node in _nodes(algebra):
        if node.name in ("BGP", "TriplesBlock"):
            for _, p, o in _triple_patterns(node):
                if p in columns and isinstance(o, Variable):
                    bound[o] = columns[p]
                elif p in columns and isinstance(o, Literal):
                    texts, numbers = _literals([o])
                    found.append(Kept((columns[p],), True, "=", texts, numbers))
    for node in _filters(algebra):
        left, op, right = node["expr"], node["op"], node["other"]
        values = right if isinstance(right, list) else [right]
        op = str(op)
        if isinstance(left, Literal) and not isinstance(right, list):
            # 'a' = ?c: the same as ?c = 'a' (80 < ?p as ?p > 80).
            left, values, op = right, [left], _FLIPPED.get(op, op)
        read = sorted(_variables(left), key=str)
        held = tuple(bound[v] for v in read if v in bound)
        if not held:
            continue
        texts, numbers = _literals(values)
        found.append(Kept(held, isinstance(left, Variable), op, texts, numbers))
    return found


def untold(
    snapshot: KnowledgeSnapshot, question: str, sparql: str, told: Iterable[str] = ()
) -> list[str]:
    """The conditions of the SPARQL on a value nothing given asks for, each as
    `column = 'value'`, in the order written; [] when it does not parse (its own check
    says so)."""
    return untold_in(given(snapshot, question, told), sparql_conditions(snapshot, sparql))


# ---- SQL

_SQL_OPS: dict[type[exp.Expr], str] = {
    exp.EQ: "=",
    exp.NEQ: "!=",
    exp.GT: ">",
    exp.GTE: ">=",
    exp.LT: "<",
    exp.LTE: "<=",
}
# How a comparison under a NOT compares.
_TURNED = {"=": "!=", "IN": "NOT IN", "LIKE": "NOT LIKE", "NOT LIKE": "LIKE"}
# The calls a column is compared through as itself (its letters' case, its spaces, its type).
_AS_ITSELF = (exp.Lower, exp.Upper, exp.Trim, exp.Cast, exp.TryCast, exp.Paren)


# The calls reading one field of a column's JSON text (its JSONPath their path).
_JSON_READS = (exp.JSONExtractScalar, exp.JSONExtract, exp.JSONValue)
# SQL/JSON's path modes (JSON_VALUE's 'lax $.a'): how a path is read, not its keys.
_PATH_MODE = re.compile(r"^\s*(?:lax|strict)\s+", re.IGNORECASE)


def _itself(node: exp.Expr) -> exp.Expr:
    while isinstance(node, _AS_ITSELF):
        node = node.this
    return node


def _keys(path: exp.Expr | None) -> tuple[str, ...] | None:
    """The keys a JSONPath names from the object's root ($.a.b: a, b); None for a path of
    any other step (an element, a wildcard) or one not written out."""
    from sqlglot.jsonpath import parse as parse_path

    if isinstance(path, exp.Literal) and path.is_string:
        try:
            path = parse_path(_PATH_MODE.sub("", path.this))
        except sqlglot.errors.SqlglotError:
            return None
    if not isinstance(path, exp.JSONPath):
        return None
    root, *steps = path.expressions
    if not isinstance(root, exp.JSONPathRoot) or not steps:
        return None
    keys = [s.this for s in steps if isinstance(s, exp.JSONPathKey) and isinstance(s.this, str)]
    return tuple(keys) if len(keys) == len(steps) else None


def _json_field(node: exp.Expr) -> tuple[exp.Column, tuple[str, ...]] | None:
    """The column and the field's keys a side reads as that field itself
    (json_extract_scalar(c, '$.a.b'), json_extract, json_value, through _AS_ITSELF);
    None for any other side."""
    read = _itself(node)
    if not isinstance(read, _JSON_READS):
        return None
    source = _itself(read.this)
    path = read.args.get("path") if isinstance(read, exp.JSONValue) else read.expression
    keys = _keys(path)
    return (source, keys) if isinstance(source, exp.Column) and keys else None


def _field(column: ColumnKnowledge, keys: tuple[str, ...]) -> ColumnKnowledge:
    """The field `keys` of the JSON column as a column of its own (json_columns'): the
    catalog's when it knows the field, else one of that name holding no labels."""
    from core.knowledge.json_columns import field_column

    for known in column.json_fields:
        if tuple(known.path) == keys and known.kind != "array":
            return field_column(column, known)
    return ColumnKnowledge(name=f"{column.name}.{'.'.join(keys)}", type="string", role="dimension")


def _literal(node: exp.Expr | None) -> exp.Literal | None:
    """A literal as written ('a', 5, -5, CAST('5' AS DOUBLE)); None otherwise."""
    if node is None:
        return None
    if isinstance(node, exp.Neg) and isinstance(node.this, exp.Literal):
        return exp.Literal.number(f"-{node.this.this}")
    node = _itself(node)
    return node if isinstance(node, exp.Literal) else None


def _sql_compared(part: exp.Expr) -> tuple[exp.Expr, str, list[exp.Literal]] | None:
    """A comparison's side that reads the rows, how it compares, the literals it compares
    with; None for what is no comparison. Two sides of rows (a join's keys, a column with
    another) compare with no literal."""
    if isinstance(part, exp.In):
        values = [_literal(v) for v in part.expressions]
        return part.this, "IN", [v for v in values if v is not None]
    if isinstance(part, exp.Between):
        bounds = [_literal(part.args.get("low")), _literal(part.args.get("high"))]
        return part.this, "BETWEEN", [v for v in bounds if v is not None]
    if isinstance(part, exp.Like | exp.ILike):
        pattern = _literal(part.expression)
        op = "NOT LIKE" if said_not(part) else "LIKE"
        return part.this, op, [pattern] if pattern is not None else []
    op = _SQL_OPS.get(type(part))
    if op is None or not isinstance(part, exp.Binary):
        return None
    left, right = part.left, part.right
    if (value := _literal(right)) is not None:
        return left, op, [value]
    if (value := _literal(left)) is not None:
        return right, _FLIPPED.get(op, op), [value]  # 80 < p: p > 80
    return exp.Tuple(expressions=[left.copy(), right.copy()]), op, []


def columns_read(
    snapshot: KnowledgeSnapshot, tree: exp.Expr
) -> Callable[[exp.Column], list[tuple[TableKnowledge, ColumnKnowledge]]]:
    """The catalog columns each column of an SQL may be: one named through an alias of a table it
    reads is that table's, one named otherwise (a CTE's, a subquery's output) any table it reads
    holding that name."""
    from core.knowledge.identifiers import physical_ids

    known = physical_ids(snapshot)
    by_id = {t.id: t for t in snapshot.tables}
    by_name: dict[str, list[TableKnowledge]] = {}
    for t in snapshot.tables:
        by_name.setdefault(t.name.lower(), []).append(t)
    aliases: dict[str, TableKnowledge] = {}
    read: list[TableKnowledge] = []
    for node in tree.find_all(exp.Table):
        named = known.get(f"{node.db}.{node.name}".lower()) if node.db else None
        alone = by_name.get(node.name.lower(), [])
        table = by_id.get(named) if named else (alone[0] if len(alone) == 1 else None)
        if table is None:
            continue
        aliases[node.alias_or_name.lower()] = table
        if table not in read:
            read.append(table)

    def resolved(column: exp.Column) -> list[tuple[TableKnowledge, ColumnKnowledge]]:
        name = column.name.casefold()
        owner = aliases.get(column.table.lower()) if column.table else None
        tables = [owner] if owner is not None else read
        return [(t, c) for t in tables for c in t.columns if c.name.casefold() == name]

    return resolved


def sql_conditions(snapshot: KnowledgeSnapshot, sql: str) -> list[Kept]:
    """The conditions of the SQL: each comparison in a WHERE, a HAVING or a join's ON (of
    any level: a CTE's, a subquery's), read by the catalog columns its side of the rows
    reads; a column named through an alias of a table it reads is that table's, one named
    otherwise (a CTE's, a subquery's output) any table it reads holding that name. A field
    of a column's JSON text read as itself (json_extract_scalar(c, '$.a.b')) is that
    field's, compared as a column is. [] when it does not parse (its run says why)."""
    try:
        tree = sqlglot.parse_one(sql, dialect="trino")
    except sqlglot.errors.SqlglotError:
        return []
    if tree is None:
        return []
    resolved = columns_read(snapshot, tree)
    clauses = [w.this for w in tree.find_all(exp.Where, exp.Having)]
    clauses += [j.args["on"] for j in tree.find_all(exp.Join) if j.args.get("on") is not None]
    seen: set[int] = set()
    found: list[Kept] = []
    for clause in clauses:
        for part in clause.find_all(exp.Predicate):
            if id(part) in seen or (compared := _sql_compared(part)) is None:
                continue
            seen.add(id(part))
            side, op, literals = compared
            if isinstance(part.parent, exp.Not):
                op = _TURNED.get(op, op)
            field = _json_field(side)
            if field is not None:
                # A field read as itself is the field's condition (and its JSON column's,
                # the column a restricting word may be recorded by).
                source, keys = field
                held = {
                    (t.id, f.name): (t, f)
                    for t, c in resolved(source)
                    for f in (_field(c, keys), c)
                }
            else:
                read_by = (
                    [side] if isinstance(side, exp.Column) else list(side.find_all(exp.Column))
                )
                held = {(t.id, c.name): (t, c) for column in read_by for t, c in resolved(column)}
            columns = tuple(held.values())
            if not columns:
                continue
            texts = tuple(str(v.this) for v in literals if v.is_string)
            numbers = tuple(str(v.this) for v in literals if not v.is_string)
            direct = field is not None or isinstance(_itself(side), exp.Column)
            found.append(Kept(columns, direct, op, texts, numbers))
    return found


# ---- QuerySpec


def spec_conditions(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[Kept]:
    """The conditions of a spec as its writer wrote them: its own, its measures', its row
    sets' and its inner query's, each on a catalog column, and those on what rows come to
    (_figure_conditions); one the code placed for a concept a person defined
    (Condition.defined) is the definition's, not read. A value is a text where its column
    holds texts, else a number."""
    from core.query.default_filter import _conditions

    by_id = {t.id: t for t in snapshot.tables}
    projected = _inner_columns(spec)
    # _conditions also traverses labels and cases: those class rows and leave none out, so they
    # do not establish that a column of the inner question's rows was filtered by. What keeps
    # the rows of one figure does, as it does where that names the column itself.
    kept_by = [spec.filters, *(m.filters for m in spec.measures)]
    outer_rows = {id(c) for part in kept_by for c in _conditions(part)} if projected else set()
    limits = _limits(spec)
    found: list[Kept] = []
    for c in _conditions(spec):
        if c.defined is not None or c.code_set is not None:
            continue
        table_id, name = c.table, c.column
        if (
            table_id == "over"
            and id(c) in outer_rows
            and name in projected
            and not (c.via or c.reading)
        ):
            dim = projected[name]
            table_id, name = dim.table, dim.column
        table = by_id.get(snapshot.table_aliases.get(table_id, table_id))
        column = next((x for x in table.columns if x.name == name), None) if table else None
        if table is not None and column is None and (part := part_of(table, name)) is not None:
            # A part of a date (its day of the week, its hour) stands in no catalog; the date's own
            # column names it too. Its numbers are the calendar's, days and hours as everyone
            # counts them, and no text has to write that a Saturday is 6.
            dated, of = part
            found.append(
                Kept(((table, part_column(dated, of)), (table, dated)), True, c.op, (), ())
            )
            continue
        if table is None or column is None:
            continue
        values = [str(v) for v in (c.value if isinstance(c.value, list) else [c.value]) if v]
        text = column.type.lower().startswith(("string", "varchar", "char"))
        op = c.op.upper() if c.op in ("in", "not in") else c.op
        found.append(
            Kept(
                ((table, column),),
                True,
                op,
                tuple(values) if text and c.op not in ("like", "not like") else (),
                () if text or id(c) in limits else tuple(values),
            )
        )
    return [*found, *_figure_conditions(snapshot, by_id, spec, limits)]


def _inner_columns(spec: QuerySpec) -> dict[str, Dimension]:
    """What the places of an inner question's rows (d0) are, of those that hold a column of the
    catalog as it is, by whichever relationship it is read: never a part of a date, a range, a
    label or a thing's belonging somewhere."""
    return {
        f"d{at}": d
        for at, d in enumerate(spec.over.dimensions if spec.over is not None else ())
        if d.column and not (d.time_grain or d.bins or d.labels or d.membership)
    }


# What keeps a metric's rows by one thing of a column: by one value, or by holding one.
_BY_ONE = ("=", "is not null")


def kept_unwritten(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[Kept]:
    """What keeps the rows of a spec that its writer wrote no condition for: the period its rows
    are counted by, on each column it is read on, and the one thing a metric it counts is defined
    to keep. "The loans returned in March" are those of a return day in March, and "the overdue
    loans" are what the metric of that name counts: such words were read as kept by nothing, and
    the spec sent back to be written again as it was (2026-12-31)."""
    from core.query.spec_forms import read_on

    def held(table_id: str, name: str) -> _Columns:
        table = tables.get(snapshot.table_aliases.get(table_id, table_id))
        columns = table.columns if table is not None else ()
        return tuple((table, c) for c in columns if table is not None and c.name == name)

    tables = {t.id: t for t in snapshot.tables}
    metrics = {m.id: m for m in snapshot.metrics}
    found: list[Kept] = []
    for asked in (spec, *([spec.over] if spec.over is not None else [])):
        relative = asked.period_relative if asked is spec else None
        for period in (asked.period, relative):
            for table_id, name, _ in read_on(period, asked.measures, snapshot) if period else ():
                found.append(Kept(held(table_id, name), False, "BETWEEN", period=True))
        for metric in (metrics[m.metric] for m in asked.measures if m.metric in metrics):
            names = [metric.name, metric.label, *metric.synonyms]
            names += [w for form in metric.i18n.values() for w in (form.label, *form.synonyms)]
            found += [
                Kept(columns, False, f.op, called=tuple(names))
                for f in metric.filters
                if f.op in _BY_ONE
                and not _another_said(columns := held(metric.table, f.column), f.value, names)
            ]
    return [k for k in found if k.columns]


def _another_said(columns: _Columns, value: object, names: list[str]) -> bool:
    """Whether what a metric is called names a value of the column it keeps rows by beside its own
    ("renewals, of renewals and first loans"): which of them a word means is not told by it."""
    for _, column in columns:
        for other in {*column.values, *column.value_labels} - {str(value)}:
            label = column.value_labels.get(other)
            called = [other, *([label.display, label.meaning] if label is not None else [])]
            if any(w.strip() and said(w, names) for w in called):
                return True
    return False


def _nested[T: BaseModel](value: Any, kind: type[T]) -> Iterator[T]:
    """Each model of `kind` a spec holds, wherever it stands."""
    if isinstance(value, kind):
        yield value
    if isinstance(value, BaseModel):
        for _, child in value:
            yield from _nested(child, kind)
    elif isinstance(value, list):
        for child in value:
            yield from _nested(child, kind)


def _limits(spec: QuerySpec) -> set[int]:
    """The comparisons of a spec that keep a number of the row within a limit, by their ids: of
    a case that is the limit on one side of it and the number itself on the other ("a score is
    never under 0"). The limit is what the number may come to, and cuts no word of the question
    off (2026-12-27: a score's own floor of 0 was sent back as a guessed cut-off)."""
    from core.query.spec import Case, ColumnRef, Condition, ConditionTree, Expression

    def compared(when: Condition | ConditionTree) -> tuple[int, Expression, str] | None:
        """What compares a number of the row with one written, that number and the one."""
        if isinstance(when, Condition):
            read = Expression(column=ColumnRef(table=when.table, column=when.column, via=when.via))
            return id(when), read, str(when.value)
        if when.compared is None or when.compared.value is None:
            return None
        return id(when.compared), when.compared.expression, _plain(when.compared.value)

    found = set()
    for case in _nested(spec, Case):
        read = compared(case.branches[0].when) if len(case.branches) == 1 else None
        if read is None or case.otherwise is None:
            continue
        at, number, limit = read
        ends = (case.branches[0].then, case.otherwise)
        for one, other in (ends, ends[::-1]):
            if one.number is not None and _plain(one.number) == limit and other == number:
                found.add(at)
    return found


def _figure_conditions(
    snapshot: KnowledgeSnapshot,
    tables: Mapping[str, TableKnowledge],
    spec: QuerySpec,
    limits: AbstractSet[int] = frozenset(),
) -> list[Kept]:
    """The conditions of a spec on what rows come to, never a column compared itself: what a
    subject's rows in a table come to (rows_in.having), or that it has any there; a number
    computed on each row; two columns of a row; a group's figure (compare). A word kept so
    ("big spenders", told "500 or more in all") was read as kept by nothing, and its spec
    sent back to be written again as it was (2026-12-23: 16 of 16)."""
    from core.query.spec import ColumnRef, ColumnsCompared, NumbersCompared, RowsIn

    metrics = {m.id: m for m in snapshot.metrics}

    def held(places: Iterable[tuple[str | None, str | None]]) -> _Columns:
        found = {}
        for table_id, name in places:
            table = tables.get(snapshot.table_aliases.get(table_id, table_id)) if table_id else None
            for c in table.columns if table is not None else ():
                # Rows counted, or only there: by what says which rows they are, and when.
                if c.name == name or (name is None and (c.role == "identifier" or is_time(c))):
                    found[(table_id, c.name)] = (table, c)
        return tuple(found.values())

    def measured(m: Measure) -> _Columns:
        metric = metrics.get(m.metric or "")
        own = (metric.table, metric.target_column) if metric else (m.table, m.column)
        named = [(r.table, r.column) for r in _nested(m.expression, ColumnRef)]
        return held([own, *named] if metric or not named else named)

    found: list[Kept] = []
    for rows in _nested(spec, RowsIn):
        if (limit := rows.having) is not None:
            read = [(rows.table, f.column) for f in limit.figures if f.expression is None]
            read += [(r.table, r.column) for r in _nested(limit.figures, ColumnRef)]
            columns = held(read or [(rows.table, limit.column)])
            found.append(Kept(columns, False, limit.op, (), (_plain(limit.value),)))
        found.append(Kept(held([(rows.table, None)]), False, "IN" if rows.present else "NOT IN"))
    for row in _nested(spec, NumbersCompared):
        read = [(r.table, r.column) for r in _nested(row, ColumnRef)]
        numbers = () if id(row) in limits else _numbers(row.value)
        found.append(Kept(held(read), False, row.op, (), numbers))
    for pair in _nested(spec, ColumnsCompared):
        both = [(r.table, r.column) for r in (pair.column, pair.other)]
        found.append(Kept(held(both), False, pair.op))
    for query in (spec, *([spec.over] if spec.over is not None else [])):
        for c in query.compare:
            if c.measure < len(query.measures):
                columns = measured(query.measures[c.measure])
                found.append(Kept(columns, False, c.op, (), _numbers(c.value)))
    return [k for k in found if k.columns]


def _plain(value: float) -> str:
    """A number as a person writes it: 500, 0.7, never 500.0 or 1e+16."""
    return format(Decimal(repr(value)).normalize(), "f")


def _numbers(value: float | None) -> tuple[str, ...]:
    return () if value is None else (_plain(value),)


def sent_notes(conditions: list[str]) -> list[Note]:
    """The answer's note of each condition sent back (untold_in's `table.column = 'value'`):
    the column and the value."""
    found = []
    for written in conditions:
        column, _, value = written.partition(" = '")
        found.append(note("sent_back.untold_value", column=column, value=value.removesuffix("'")))
    return found


def repair(conditions: list[str], ask: str = ASK_UNDEFINED, *, ruled: bool = False) -> str:
    """What the model is told of conditions nothing it was given asks for; `ask`, how its
    path asks a word back; `ruled`, whether it was given documents' statements: a code none
    of them writes may be how the data holds a state one of them names ("a void line counts
    for nothing", 'V')."""
    of_a_rule = (
        "document_rules가 말로 적은 상태를 그 코드로 읽은 조건이면 그대로 두세요. " if ruled else ""
    )
    return (
        UNTOLD_SAID
        + " "
        + ", ".join(conditions)
        + ". 질문이 묻지 않은 조건이면 빼세요. 질문의 말이 그 값을 뜻한다면 그대로 두세요. "
        + of_a_rule
        + "질문의 말이 세는 행을 좁히는데 주어진 어디에도 그 뜻이 없다면, 값을 지어내지 말고 "
        f"answerable=false로 두고 {ask} 되물으세요."
    )
