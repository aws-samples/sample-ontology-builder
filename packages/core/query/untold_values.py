"""The values a written query keeps rows by that nothing it was given asks for.

A condition on a value ("intcheck = 'Passed'") is the question's when the question, a
person's answer to a question asked back (a term of the conversation), a term or a
metric's definition, or the code's own scope (the question's periods, its family) says
that value; or when the value's label, as the knowledge holds it, is what the question
says. So is one a document's statement the writer was given says (KnowledgeSnapshot.
_document_rules): its list of a column's codes, the state it leaves out. Read as nobody's,
the codes a document lists were sent back of 10 of 36 answers written as it says
(2026-12-24). A value read from the catalog's examples of a column alone (its `values`) is no
one's condition: kept, it leaves out rows nobody left out (2026-12-04: a high-risk list
missing three of its top five to a check no one asked about). Read as structure: the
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
import unicodedata
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING, Any

import sqlglot
from pydantic import BaseModel
from rdflib import Literal, URIRef, Variable
from rdflib.namespace import XSD
from rdflib.plugins.sparql.parserutils import CompValue
from sqlglot import exp

from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.knowledge.rdf import column_property
from core.knowledge.sql import is_time
from core.query.notes import Note, note
from core.query.restricting_words import ASK_UNDEFINED

if TYPE_CHECKING:
    from core.query.spec import Measure, QuerySpec

# The comparisons that keep rows by a value as it is written (a range, a pattern or a
# function of it is not read here).
_KEEPS = {"=", "!=", "IN", "NOT IN"}
# How what is sent back begins (a writer's loop tells its own send-back by it).
UNTOLD_SAID = "질문, 사용자가 알려 준 답, 용어나 지표의 정의 어디에도 없는 값으로 행을 거릅니다:"


def _folded(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


# Scripts that write no space between a word and what attaches to it (Hangul particles,
# kana, ideographs): a word ending in one is whole where the next letters begin.
_UNSPACED = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af\uf900-\ufaff]")


def _said(value: str, texts: Iterable[str]) -> bool:
    """Whether the value is written in one of the texts, as a whole (not inside a longer
    word: 'Y' is not said by 'Yes'); an edge in a script written without spaces needs no
    boundary ('통과' is said by '통과한')."""
    wanted = _folded(value).strip()
    if not wanted:
        return True
    # A letter of those scripts beside it is what attaches to it ('LIC-0002의'): only a
    # letter of a spaced script continues a word ('Low' is not said by 'Lower').
    spaced = r"[^\W" + _UNSPACED.pattern[1:-1] + "]"
    before = "" if _UNSPACED.match(wanted[0]) else rf"(?<!{spaced})"
    after = "" if _UNSPACED.match(wanted[-1]) else rf"(?!{spaced})"
    pattern = re.compile(before + re.escape(wanted) + after)
    return any(pattern.search(_folded(t)) for t in texts)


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


def _labelled(column: ColumnKnowledge, value: str, question: str) -> bool:
    """Whether the question says the value by its label (a code's display name or
    meaning, as the knowledge holds it)."""
    label = column.value_labels.get(value)
    return label is not None and _said_any((label.display, label.meaning), question)


def _said_any(names: Iterable[str], text: str) -> bool:
    return any(name.strip() and _said(name, [text]) for name in names)


# What sets a code apart from the words around it: a quote, a bracket, "=" or ":".
_OPENS, _CLOSES = "\"'(\\[=:\u201c\u2018\u300c\u300e", "\"')\\]=:\u201d\u2019\u300d\u300f"
# Where a sentence begins.
_BEGINS = re.compile(r"(?:^|[.!?\u3002\n])\s*$")


def _writes(value: str, statement: str) -> bool:
    """Whether a document's statement writes the value as the data holds it. A page of rules
    has every short word and small number somewhere, so a code of one or two letters is
    said in its own case and never as the word a sentence begins with ('A' by "A (settled)",
    never by "A missing day counts"), and a short number only where it is set apart as a
    code is ("3 (cancelled)", "'3'", never "3 working days"). Any other value is said as the
    question says one (_said)."""
    wanted = unicodedata.normalize("NFKC", value).strip()
    number = wanted.isdecimal()
    if len(wanted) > (3 if number else 2):
        return _said(value, [statement])
    text = unicodedata.normalize("NFKC", statement)
    for found in re.finditer(rf"(?<![A-Za-z0-9_]){re.escape(wanted)}(?![A-Za-z0-9_])", text):
        before, after = text[: found.start()], text[found.end() :]
        if number:
            if re.search(rf"[{_OPENS}]\s*$", before) and re.match(rf"\s*[{_CLOSES}]", after):
                return True
            if re.match(r"\s*(?:[=:]\s*|\(\s*)[^\W\d_]", after):
                return True
        elif not (_BEGINS.search(before) and re.match(r"\s+[^\W\d_]", after)):
            return True
    return False


@dataclass(frozen=True)
class Given:
    """What a written query was given (_told), read once: what its values may be said by."""

    question: str
    texts: tuple[str, ...]
    # The documents' statements its writer was given (_writes).
    rules: tuple[str, ...] = ()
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

    def says(self, column: ColumnKnowledge, value: str) -> bool:
        """Whether a text value of `column` is said: by its letters, or by its label (its
        own, or its code dictionary's name of it), in the question or in a document's
        statement."""
        if _said(value, self.texts):
            return True
        name = self._names.get(column.code_domain or "", {}).get(value, "")
        return any(
            _labelled(column, value, text) or _said_any([name], text)
            for text in (self.question, *self.rules)
        ) or any(_writes(value, statement) for statement in self.rules)

    def says_number(self, value: str) -> bool:
        """Whether every number `value` writes is one a given text writes (told_parts'
        reading of a number: digits, a decimal part, thousands grouped)."""
        from core.query.told_parts import numbers

        return all(n in self._numbers for n in numbers(value))

    def quotes(self, words: str) -> bool:
        """Whether `words` are written in a given text as a whole (the question's, a
        person's reply's; never a document's statement, which is not the question's)."""
        return bool(words.strip()) and _said(words, self.texts)


def given(snapshot: KnowledgeSnapshot, question: str, told: Iterable[str] = ()) -> Given:
    """What a query written for `question` was given: the question, `told` (what the code
    put beside it, the conversation's answers), the terms, the metrics' definitions, the
    source context and the documents' statements."""
    from core.query.told_parts import numbers

    texts = tuple(_told(snapshot, question, told))
    rules = tuple(rule["says"] for rule in snapshot._document_rules)
    names = {d.id: d.values for d in snapshot.code_domains if d.values}
    said = frozenset(n for t in (*texts, *rules) for n in numbers(t))
    return Given(question, texts, rules, said, names, snapshot)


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
            if any(given.says(c, value) for _, c in columns):
                continue
            table, column = columns[0]
            written = f"{table.name}.{column.name} = '{value}'"
            if written not in said:
                said.append(written)
    return said


# ---- SPARQL


def _filters(algebra: Any) -> Iterator[CompValue]:
    """The comparisons of every FILTER (HAVING too) of the algebra."""
    from core.query.sparql import _nodes

    for node in _nodes(algebra):
        if node.name == "Filter":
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
        return part.this, "LIKE", [pattern] if pattern is not None else []
    op = _SQL_OPS.get(type(part))
    if op is None or not isinstance(part, exp.Binary):
        return None
    left, right = part.left, part.right
    if (value := _literal(right)) is not None:
        return left, op, [value]
    if (value := _literal(left)) is not None:
        return right, _FLIPPED.get(op, op), [value]  # 80 < p: p > 80
    return exp.Tuple(expressions=[left.copy(), right.copy()]), op, []


def sql_conditions(snapshot: KnowledgeSnapshot, sql: str) -> list[Kept]:
    """The conditions of the SQL: each comparison in a WHERE, a HAVING or a join's ON (of
    any level: a CTE's, a subquery's), read by the catalog columns its side of the rows
    reads; a column named through an alias of a table it reads is that table's, one named
    otherwise (a CTE's, a subquery's output) any table it reads holding that name. A field
    of a column's JSON text read as itself (json_extract_scalar(c, '$.a.b')) is that
    field's, compared as a column is. [] when it does not parse (its run says why)."""
    from core.knowledge.identifiers import physical_ids

    try:
        tree = sqlglot.parse_one(sql, dialect="trino")
    except sqlglot.errors.SqlglotError:
        return []
    if tree is None:
        return []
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
            if isinstance(part.parent, exp.Not) and op in ("=", "IN"):
                op = "!=" if op == "=" else "NOT IN"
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
    from core.query.over_columns import direct_dimensions

    by_id = {t.id: t for t in snapshot.tables}
    projected = direct_dimensions(spec.over) if spec.over else {}
    # _conditions also traverses labels and local measure filters; those do not
    # establish that the outer report filtered this source dimension.
    outer_rows = {id(c) for c in _conditions(spec.filters)} if projected else set()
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
                () if text else tuple(values),
            )
        )
    return [*found, *_figure_conditions(snapshot, by_id, spec)]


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


def _figure_conditions(
    snapshot: KnowledgeSnapshot, tables: Mapping[str, TableKnowledge], spec: QuerySpec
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
        if rows.having is not None:
            columns = held([(rows.table, rows.having.column)])
            found.append(Kept(columns, False, rows.having.op, (), (_plain(rows.having.value),)))
        found.append(Kept(held([(rows.table, None)]), False, "IN" if rows.present else "NOT IN"))
    for row in _nested(spec, NumbersCompared):
        read = [(r.table, r.column) for r in _nested(row, ColumnRef)]
        found.append(Kept(held(read), False, row.op, (), _numbers(row.value)))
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
