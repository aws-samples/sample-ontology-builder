"""Display a confirmed fixed-width identifier without its ASCII storage padding."""

import re

import sqlglot
from sqlglot import exp
from sqlglot.errors import OptimizeError
from sqlglot.optimizer.scope import Scope, build_scope

from core.knowledge.model import KnowledgeSnapshot
from core.sqltree import UNREAD

_REQUEST = re.compile(r"\bIDs?\b.*\b(?:as|into) a single comma-separated string[.!?]?\s*$", re.I)
_CHAR = re.compile(r"char(?:acter)?\(\d+\)", re.I)
_DOCUMENTED = re.compile(r"^(?:a |an )?char(?:acter)?\(\d+\) primary key\b", re.I)


def _source(scope: Scope, column: exp.Column, snapshot: KnowledgeSnapshot):
    while True:
        sources = scope.selected_sources
        key = column.table or (next(iter(sources)) if len(sources) == 1 else "")
        if key not in sources:
            return None
        _, source = sources[key]
        if isinstance(source, exp.Table):
            table = next(
                (
                    t
                    for t in snapshot.tables
                    if t.id.casefold() == f"{source.db}.{source.name}".casefold()
                ),
                None,
            )
            if not table or column.name not in table.key_columns:
                return None
            return next((field for field in table.columns if field.name == column.name), None)
        if not isinstance(source, Scope) or not isinstance(source.expression, exp.Select):
            return None
        fields = [f for f in source.expression.expressions if f.alias_or_name == column.name]
        if len(fields) != 1:
            return None
        field = fields[0].unalias()
        if type(field) is exp.Cast and field.to.is_type("VARCHAR") and not field.to.expressions:
            field = field.this
        if not isinstance(field, exp.Column):
            return None
        scope, column = source, field


def displayed(sql: str, question: str, snapshot: KnowledgeSnapshot) -> str:
    if snapshot._hidden or snapshot._scoped or not _REQUEST.search(question):
        return sql
    if re.search(
        r'\b(?:raw|exact|padding|space|whitespace|without|example|preserve|do not)\b|["\']',
        question,
        re.I,
    ):
        return sql
    try:
        tree = sqlglot.parse_one(sql, read="trino")
        if not isinstance(tree, exp.Select) or len(tree.expressions) != 1:
            return sql
        join = tree.expressions[0].unalias()
        if (
            not isinstance(join, exp.ArrayToString)
            or not isinstance(join.expression, exp.Literal)
            or join.expression.this not in (",", ", ")
        ):
            return sql
        agg = join.this
        if not isinstance(agg, exp.ArrayAgg) or not isinstance(agg.this, exp.Order):
            return sql
        col = agg.this.this
        scope = build_scope(tree)
        if not scope or not isinstance(col, exp.Column):
            return sql
        field = _source(scope, col, snapshot)
        if field is None or not (
            _CHAR.fullmatch(field.type) or _DOCUMENTED.match(field.description or "")
        ):
            return sql
        agg.this.set(
            "this",
            exp.Trim(this=col.copy(), position="TRAILING", expression=exp.Literal.string(" ")),
        )
        join.set("expression", exp.Literal.string(", "))
        return tree.sql("trino")
    except (*UNREAD, OptimizeError):
        return sql
