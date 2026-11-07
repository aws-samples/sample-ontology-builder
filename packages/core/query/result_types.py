"""Conservative temporal output proof through SQL scopes and catalog types."""

from collections.abc import Iterable

from sqlglot import exp
from sqlglot.errors import OptimizeError, SqlglotError
from sqlglot.optimizer.scope import Scope, build_scope

from core.knowledge.identifiers import physical_ids
from core.knowledge.model import KnowledgeSnapshot, TableKnowledge
from core.knowledge.sql import execution_tables, with_row_rules
from core.query.firewall import EVERYTHING, Refused, _check_bound, _parse

_UNITS = frozenset({"year", "quarter", "month", "week", "day", "hour", "minute", "second"})
_Seen = frozenset[tuple[int, str, bool]]


def same_copy_column_types(sql: str, snapshot: KnowledgeSnapshot, old: str, new: str) -> bool:
    """A proved window can move only if the source columns it reads retain their types.

    Reuse the firewall's bound scopes, including star expansion and CTEs. Columns
    unrelated to this SQL may differ; this is not a new permission check.
    """
    tables = execution_tables(with_row_rules(snapshot))
    before, after = tables.get(old), tables.get(new)
    if before is None or after is None:
        return False
    source = {t.id: t for t in tables.values() if t.source_id == before.source_id}
    known = {f"{t.database}.{t.name}".lower(): t.id for t in source.values()}
    if len(known) != len(source):
        return False
    columns = {name: {c.name.lower() for c in table.columns} for name, table in source.items()}
    try:
        levels = _check_bound(_parse(sql), known, columns, EVERYTHING)
    except Refused, SqlglotError, KeyError, ValueError:
        return False
    used = set()
    for level in levels:
        for column in level.columns:
            owner = level.sources.get(column.table)
            if (
                isinstance(owner, exp.Table)
                and known.get(f"{owner.db}.{owner.name}".lower()) == old
            ):
                used.add(column.name.lower())
    before_types = {c.name.lower(): c.type.strip().casefold() for c in before.columns}
    after_types = {c.name.lower(): c.type.strip().casefold() for c in after.columns}
    return bool(used) and all(
        before_types.get(name) and before_types[name] == after_types.get(name) for name in used
    )


def proven_temporal_output(query: exp.Select, name: str, snapshot: KnowledgeSnapshot) -> bool:
    """Prove a data-dependent DATE/TIMESTAMP output through supported conversions.

    This proves the output's temporal type, not that the question intends a time
    series. Raw text and constants do not prove an axis. The producer separately
    establishes its aggregate/group lineage and explicit temporal intent.
    """
    physical = physical_ids(snapshot)
    tables = {table.id: table for table in snapshot.tables}

    def table_of(source: exp.Table) -> TableKnowledge | None:
        if not source.db or source.catalog:
            return None
        ident = physical.get(f"{source.db}.{source.name}".lower())
        return tables.get(ident) if ident is not None else None

    def output(scope: Scope, wanted: str) -> tuple[bool | None, exp.Expr | None]:
        if not isinstance(scope.expression, exp.Select):
            return None, None
        values = scope.expression.expressions
        if any(value.is_star for value in values):
            return None, None
        names = scope.outer_columns or [value.alias_or_name for value in values]
        if len(names) != len(values) or not all(names):
            return None, None
        positions = [i for i, n in enumerate(names) if n.casefold() == wanted.casefold()]
        if len(positions) != 1:
            return (False, None) if not positions else (None, None)
        value = values[positions[0]]
        return True, value.this if isinstance(value, exp.Alias) else value

    def source_has(source: Scope | exp.Table, name: str) -> bool | None:
        if isinstance(source, Scope):
            return output(source, name)[0]
        table = table_of(source)
        if table is None:
            return None
        matches = [c for c in table.columns if c.name.casefold() == name.casefold()]
        return len(matches) == 1 if len(matches) < 2 else None

    def resolve_column(
        column: exp.Column, scope: Scope, seen: _Seen, *, text: bool = False
    ) -> bool:
        sources = scope.selected_sources
        candidates: list[Scope | exp.Table] = []
        if column.table:
            candidates = [
                source
                for alias, (_, source) in sources.items()
                if alias.casefold() == column.table.casefold()
            ]
        else:
            candidates = [
                source
                for _, source in sources.values()
                if source_has(source, column.name) is not False
            ]
        if len(candidates) != 1:
            return False
        source = candidates[0]
        if isinstance(source, Scope):
            if column.db or column.catalog:
                return False
            return resolve_output(source, column.name, seen, text=text)
        if column.catalog or (column.db and column.db.casefold() != source.db.casefold()):
            return False
        table = table_of(source)
        if table is None:
            return False
        columns = [c for c in table.columns if c.name.casefold() == column.name.casefold()]
        kinds = ("char", "varchar", "string") if text else ("date", "timestamp")
        return len(columns) == 1 and columns[0].type.lower().startswith(kinds)

    def null_value(value: exp.Expr) -> bool:
        if isinstance(value, exp.Paren | exp.Alias):
            return null_value(value.this)
        if isinstance(value, exp.Null):
            return True
        if isinstance(value, exp.Cast):
            target = value.args.get("to")
            return (
                target is not None
                and target.sql(dialect="trino").lower().startswith(("date", "timestamp"))
                and null_value(value.this)
            )
        return False

    def branches(values: Iterable[exp.Expr | None], scope: Scope, seen: _Seen) -> bool:
        present = [value for value in values if value is not None and not null_value(value)]
        return bool(present) and all(temporal(value, scope, seen) for value in present)

    def text_value(value: exp.Expr, scope: Scope, seen: _Seen) -> bool:
        """Known row text, not a literal that would fabricate a constant calendar."""
        if isinstance(value, exp.Paren | exp.Alias):
            return text_value(value.this, scope, seen)
        if isinstance(value, exp.Column):
            return resolve_column(value, scope, seen, text=True)
        if isinstance(value, exp.Substring):
            positions = [value.args.get("start"), value.args.get("length")]
            return all(
                p is None or (isinstance(p, exp.Literal) and p.is_int) for p in positions
            ) and text_value(value.this, scope, seen)
        if isinstance(value, exp.Cast):
            target = value.args.get("to")
            return (
                target is not None
                and target.sql(dialect="trino").lower().startswith(("char", "varchar"))
                and (text_value(value.this, scope, seen) or temporal(value.this, scope, seen))
            )
        return False

    def temporal(value: exp.Expr, scope: Scope, seen: _Seen) -> bool:
        if isinstance(value, exp.Paren | exp.Alias):
            return temporal(value.this, scope, seen)
        if isinstance(value, exp.Column):
            return resolve_column(value, scope, seen)
        if isinstance(value, exp.Cast):
            target = value.args.get("to")
            return (
                target is not None
                and target.sql(dialect="trino").lower().startswith(("date", "timestamp"))
                and (temporal(value.this, scope, seen) or text_value(value.this, scope, seen))
            )
        if isinstance(value, exp.StrToTime):
            pattern = value.args.get("format")
            return (
                isinstance(pattern, exp.Literal)
                and pattern.is_string
                and bool(pattern.this)
                and text_value(value.this, scope, seen)
            )
        if isinstance(value, exp.DateTrunc | exp.TimestampTrunc):
            unit = value.args.get("unit")
            return (
                unit is not None
                and unit.name.lower() in _UNITS
                and temporal(value.this, scope, seen)
            )
        if isinstance(value, exp.Case):
            return branches(
                [
                    *(item.args.get("true") for item in value.args.get("ifs", [])),
                    value.args.get("default"),
                ],
                scope,
                seen,
            )
        if isinstance(value, exp.If):
            return branches([value.args.get("true"), value.args.get("false")], scope, seen)
        if isinstance(value, exp.Coalesce):
            return branches([value.this, *value.expressions], scope, seen)
        return False

    def resolve_output(scope: Scope, name: str, seen: _Seen, *, text: bool = False) -> bool:
        key = id(scope), name.casefold(), text
        if key in seen or len(seen) >= 32:
            return False
        found, value = output(scope, name)
        read = text_value if text else temporal
        return found is True and value is not None and read(value, scope, seen | {key})

    try:
        scope = build_scope(query.copy())
        return scope is not None and resolve_output(scope, name, frozenset())
    except OptimizeError, SqlglotError, KeyError, ValueError, RecursionError:
        return False
