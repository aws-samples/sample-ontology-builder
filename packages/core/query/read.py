"""What an answer read (answer.read): the tables, the columns their rows were matched on,
the rules that left rows out and the partitions each table was read within.

Read off the SQL as the person may see it, the one shown to them (a rule they may not
see is applied and not named, nor the table only it reads), by the firewall's own
reading of it, and off the notes the path said it with. The labels are the knowledge's
when the answer was read: a later version does not rename what an answer read.
"""

import logging
import re
from collections.abc import Iterable, Iterator
from typing import Literal

import sqlglot
from pydantic import BaseModel, Field, PrivateAttr
from sqlglot import exp

from core.knowledge.identifiers import column_parts, on_source, physical_ids, table_names
from core.knowledge.labels import labelled, table_label
from core.knowledge.model import KnowledgeSnapshot, TableKnowledge
from core.knowledge.sql import entity_rules
from core.query.firewall import Refused, reads, source_columns
from core.query.notes import Note
from core.query.ratios import Counted, ratios
from core.query.sql_reads import Condition
from core.query.text_match import said_not

log = logging.getLogger(__name__)

# How a period's partitions were chosen, as the answer says it (knowledge.sql's
# partition_pin); none of these: the question's period itself.
PERIOD_CODES = frozenset(
    {
        "period.whole",
        "period.latest",
        "period.lag_unmeasured",
        "period.partition_lag",
        "period.partition_other",
        # The plan's basis: partitions read by a date's measured lag.
        "scan.lag",
    }
)


class ReadTable(BaseModel):
    id: str  # database.table
    label: str


class ReadPopulation(BaseModel):
    """A query driven by related records, not all of their containing records.

    Both tables occur in the SQL and were visible when read. This structural fact
    says nothing about which population the person wanted or whether data is absent.
    """

    kind: Literal["related_records_only"] = "related_records_only"
    rows_from: ReadTable
    containing_records: ReadTable


class ReadJoin(BaseModel):
    """Two columns (database.table.column) rows were matched on: child and parent as the
    knowledge's join (`join`) has them, else as the SQL wrote them (`join` "")."""

    child: str
    parent: str
    join: str = ""


class ReadRule(BaseModel):
    """A rule that left rows out. `hidden`: one the person may not see, applied and not
    named (no table, column or value)."""

    how: Literal["excluded", "inherited", "hidden"]
    table: str = ""
    table_label: str = ""
    column: str = ""
    column_label: str = ""
    # excluded: the value its rows hold; inherited: the parent's rule as the note says it.
    value: str = ""


class ReadPeriod(BaseModel):
    """The partitions of a table read, from `start` to `end` as the SQL keeps them (None:
    not kept on that side, every partition when both are); `how`, the note code they
    were chosen with ("" the question's period)."""

    table: str
    key: str
    start: str | None = None
    end: str | None = None
    how: str = ""


class ReadFilter(BaseModel):
    """A condition the rows read were kept by (the question's: `country_cd in (KR, JP)`),
    of a column the person may see, with the literals the SQL shown to them compares it
    with. The partitions (periods), the rules (rules), a join's own conditions and a
    metric's own (its definition) are said where they belong, not here."""

    table: str
    column: str
    column_label: str
    op: str  # = <> > >= < <= in "not in" like "not like" between "is null" "is not null"
    values: list[str] = []


class ReadCounted(BaseModel):
    """One side of a ratio as its SQL counts it (query/ratios.py), with the knowledge's
    labels: the aggregate, the column, the tables its rows are read from, the rows it alone
    keeps (as the SQL writes them), or the SQL itself when it is none of these."""

    aggregation: str = ""
    column: str = ""
    column_label: str = ""
    tables: list[ReadTable] = []
    # The table its rows are driven from: "every Y" is counted only when it is Y's table.
    rows_from: ReadTable | None = None
    condition: str = ""
    sql: str = ""


class ReadRatio(BaseModel):
    """An answer column that is a division, and what it divides by: "X인 Y의 비율" over
    every Y or over a part of them is said here, whatever the question's words."""

    # The SQL's alias (m0): for matching, never shown. `position`: its place among the
    # answer's columns, whose label the reader sees (None: recorded before it was kept).
    column: str
    position: int | None = None
    numerator: ReadCounted
    denominator: ReadCounted


class ReadMembershipColumn(BaseModel):
    table: str
    column: str


class ReadMembershipJoin(BaseModel):
    """The registered direction and conditions, not a relationship guessed from SQL."""

    id: str
    child: ReadTable
    parent: ReadTable
    pairs: list[tuple[str, str]]
    parent_conditions: list[tuple[str, str]]


class ReadMembership(BaseModel):
    version: Literal[1] = 1
    fact: ReadMembershipColumn
    entity: ReadMembershipColumn
    category: ReadMembershipColumn
    bridge: ReadTable
    fact_path: list[ReadMembershipJoin]
    entity_join: ReadMembershipJoin
    category_join: ReadMembershipJoin
    time_basis: Literal["current"]
    null_policy: Literal["keep"]
    non_additive: Literal[True] = True
    distinct_pairs: Literal[True] = True
    category_name: ReadMembershipColumn | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class Read(BaseModel):
    knowledge_version: int
    tables: list[ReadTable]
    joins: list[ReadJoin] = []
    # False: a join's columns are computed in the query, and are not among `joins`.
    joins_complete: bool = True
    # None: the path says nothing of its rules (SQL a model wrote): not recorded, which
    # is not "none were applied".
    rules: list[ReadRule] | None = None
    periods: list[ReadPeriod] = []
    filters: list[ReadFilter] = []
    ratios: list[ReadRatio] = []
    population: ReadPopulation | None = Field(default=None, exclude_if=lambda value: value is None)
    membership: ReadMembership | None = Field(default=None, exclude_if=lambda value: value is None)
    # The columns its rules leave rows out by, as SQL writes them (_ruled): never stored.
    _ruled: tuple[str, ...] = PrivateAttr(default=())

    def with_join_ids(self, visible: set[str]) -> Read:
        """A matched column pair can belong to multiple conditional paths. Never
        expose an inferred private ID or guess another ID for the same pair."""
        if all(not j.join or j.join in visible for j in self.joins):
            return self
        joins = [
            j if not j.join or j.join in visible else j.model_copy(update={"join": ""})
            for j in self.joins
        ]
        return self.model_copy(update={"joins": joins})

    def rule_columns(self) -> list[str]:
        """The columns its rules leave rows out by (database.table.column), each by every name
        its table is written by: none of a rule the person may not see."""
        named = [r for r in self.rules or [] if r.how != "hidden" and r.column]
        return [*(f"{r.table}.{r.column}" for r in named), *self._ruled]


def _joined_containing_record(
    snapshot: KnowledgeSnapshot, query: exp.Select, table: TableKnowledge, parent: TableKnowledge
) -> bool:
    """Require the declared parent association in this exact root JOIN's ON."""
    alias = query.args["from_"].this.alias_or_name.casefold()
    joins = [
        join
        for join in query.args.get("joins", [])
        if isinstance(join.this, exp.Table)
        and f"{join.this.db}.{join.this.name}".casefold()
        == f"{parent.database}.{parent.name}".casefold()
    ]
    if len(joins) != 1:
        return False
    [joined] = joins
    on = joined.args.get("on")
    if on is None or on.find(exp.Or) is not None or joined.kind.upper() == "CROSS":
        return False
    parent_alias = joined.this.alias_or_name.casefold()

    def equalities(expression: exp.Expression) -> list[exp.EQ]:
        while isinstance(expression, exp.Paren):
            expression = expression.this
        if isinstance(expression, exp.And):
            return [*equalities(expression.this), *equalities(expression.expression)]
        return [expression] if isinstance(expression, exp.EQ) else []

    pairs = set()
    for equality in equalities(on):
        left, right = equality.this, equality.expression
        if not isinstance(left, exp.Column) or not isinstance(right, exp.Column):
            continue
        if (left.table.casefold(), right.table.casefold()) == (alias, parent_alias):
            pairs.add((left.name.casefold(), right.name.casefold()))
        elif (left.table.casefold(), right.table.casefold()) == (parent_alias, alias):
            pairs.add((right.name.casefold(), left.name.casefold()))
    return any(
        join.child_table == table.id
        and join.parent_table == parent.id
        and join.pairs
        and not join.parent_conditions
        and join.aligned_on is None
        and all(
            (child.casefold(), parent_key.casefold()) in pairs for child, parent_key in join.pairs
        )
        for join in snapshot.joins
    )


def _required_identifier_lookup(
    snapshot: KnowledgeSnapshot,
    query: exp.Select,
    table: TableKnowledge,
    parent: TableKnowledge,
    question: str,
) -> bool:
    """A child used only to resolve an explicitly stated identifier is required.

    A foreign key back to the parent is not such a lookup. Neither are status/code
    domains, even when an inferred concept happens to bind their columns.
    """
    if not question or query.find(exp.AggFunc) is not None or query.find(exp.Star) is not None:
        return False
    source = query.args["from_"].this
    alias = source.alias_or_name.casefold()
    parent_aliases = {
        item.alias_or_name.casefold()
        for item in query.find_all(exp.Table)
        if f"{item.db}.{item.name}".casefold() == f"{parent.database}.{parent.name}".casefold()
    }
    if len(parent_aliases) != 1:
        return False
    where = query.args.get("where")
    if where is None or where.find(exp.Or) is not None:
        return False
    joined = {
        column.name.casefold()
        for join in query.args.get("joins", [])
        if join.args.get("on") is not None
        for column in join.args["on"].find_all(exp.Column)
        if column.table.casefold() == alias
    }
    identified = {
        column.name.casefold()
        for column in table.columns
        if column.name.casefold() not in joined
        and not column.code_domain
        and not column.value_labels
        and (
            column.role == "identifier"
            or (
                column.role == "attribute"
                and not column.values
                and any(
                    f"{table.id}.{column.name}" in concept.identifiers
                    and any(
                        binding.table == table.id
                        and binding.columns == [column.name]
                        and binding.aligned
                        and binding.identity_scope
                        for binding in concept.bindings
                    )
                    for concept in snapshot.concepts
                )
            )
        )
    }

    def unwrap(expression: exp.Expression) -> exp.Expression:
        while isinstance(
            expression, (exp.Alias, exp.Paren, exp.Cast, exp.TryCast, exp.Lower, exp.Upper)
        ):
            expression = expression.this
        return expression

    def stated(expression: exp.Expression, *, prefix: bool = False) -> bool:
        expression = unwrap(expression)
        if not isinstance(expression, exp.Literal) or not expression.is_string:
            return False
        value = str(expression.this)
        if prefix:
            value = value.removesuffix("%")
            if "%" in value or "_" in value:
                return False
        if len(value) < 6 or any(char.isspace() for char in value):
            return False
        if not any(char.isalpha() for char in value) or not any(char.isdigit() for char in value):
            return False
        return (
            re.search(r"(?<![A-Za-z0-9_])" + re.escape(value) + r"(?![A-Za-z0-9_])", question)
            is not None
        )

    def clauses(expression: exp.Expression) -> list[exp.Expression]:
        expression = unwrap(expression)
        if isinstance(expression, exp.And):
            return [*clauses(expression.this), *clauses(expression.expression)]
        return [expression]

    constrained: set[str] = set()
    for condition in clauses(where.this):
        columns = [c for c in condition.find_all(exp.Column) if c.table.casefold() == alias]
        if not columns:
            continue
        if not isinstance(condition, (exp.EQ, exp.In, exp.Like, exp.ILike)) or said_not(condition):
            return False
        column = unwrap(condition.this)
        if (
            not isinstance(column, exp.Column)
            or column.table.casefold() != alias
            or column.name.casefold() not in identified
        ):
            return False
        values = condition.expressions if isinstance(condition, exp.In) else [condition.expression]
        if not values or any(
            not stated(value, prefix=isinstance(condition, (exp.Like, exp.ILike)))
            for value in values
        ):
            return False
        constrained.add(column.name.casefold())
    if not constrained:
        return False
    for projected in query.expressions:
        for column in projected.find_all(exp.Column):
            if column.table.casefold() == alias:
                if column.name.casefold() not in constrained or not isinstance(
                    unwrap(projected), exp.Column
                ):
                    return False
            elif column.table.casefold() not in parent_aliases:
                return False
    return True


def read_population(
    snapshot: KnowledgeSnapshot, sql: str, question: str = ""
) -> ReadPopulation | None:
    """Describe only proved array-driven reads of a visible containing table.

    The source declaration supplies the parent, never a table-name or question
    heuristic. Parent-preserving outer joins and complex scopes remain unclassified.
    """
    if not sql.strip() or not snapshot._source_context:
        return None
    try:
        statements = sqlglot.parse(sql, dialect="trino")
    except sqlglot.errors.ParseError, sqlglot.errors.TokenError:
        return None
    if len(statements) != 1 or not isinstance(statements[0], exp.Select):
        return None
    query = statements[0]
    if query.args.get("with_") or query.find(exp.Subquery) is not None:
        return None
    source = query.args.get("from_")
    if source is None or not isinstance(source.this, exp.Table):
        return None
    if any(join.side.upper() in {"RIGHT", "FULL"} for join in query.args.get("joins", [])):
        return None
    identities = physical_ids(snapshot)
    table_id = identities.get(f"{source.this.db}.{source.this.name}".casefold())
    tables = {table.id: table for table in snapshot.tables}
    declared = snapshot._source_context.get("tables", {}).get(table_id, {})
    parent_id = declared.get("root_table")
    if declared.get("role") != "array" or table_id not in tables or parent_id not in tables:
        return None
    # Read metadata is retained when a wider answer is shown in a narrower scope.
    # Naming only actual SQL reads keeps both labels within that existing guard.
    read = {
        identities.get(f"{table.db}.{table.name}".casefold()) for table in query.find_all(exp.Table)
    }
    if parent_id not in read:
        return None
    table, parent = tables[table_id], tables[parent_id]
    if table.id == parent.id or table.source_id != parent.source_id:
        return None
    if not _joined_containing_record(snapshot, query, table, parent):
        return None
    if _required_identifier_lookup(snapshot, query, table, parent, question):
        return None
    return ReadPopulation(
        rows_from=ReadTable(id=table.id, label=table.label or table.name),
        containing_records=ReadTable(id=parent.id, label=parent.label or parent.name),
    )


def answer_read(
    snapshot: KnowledgeSnapshot,
    sql: str,
    notes: Iterable[Note] | None,
    *,
    source_id: str | None = None,
    question: str = "",
) -> Read | None:
    """What `sql` (the SQL shown to the person) read, over `snapshot` (the knowledge as
    they may see it); `notes`, what the path said of it (None: it says nothing of its
    rules). None when the firewall does not read it (never an answer's SQL: it ran)."""
    if source_id is not None:
        snapshot = on_source(snapshot, source_id)
    if not question:
        from core.query.service_choice import person_words

        question = person_words() or ""
    keys = {f"{t.id}.{k.lower()}" for t in snapshot.tables for k in t.temporal_partition_keys}
    try:
        found = reads(sql, source_columns(snapshot), ranged=keys, conditioned=True)
    except Refused as refused:
        log.warning("answer.read_unread reason=%s", type(refused).__name__)
        return None
    said = list(notes) if notes is not None else []
    read = Read(
        knowledge_version=snapshot.version,
        population=read_population(snapshot, sql, question),
        tables=[ReadTable(id=t, label=table_label(snapshot, t)) for t in sorted(found.tables)],
        joins=[_join(snapshot, a, b) for a, b in found.joins],
        joins_complete=found.joins_complete,
        rules=None if notes is None else _rules(said),
        periods=[
            _period(snapshot, column, start, end, said)
            for column, (start, end) in sorted(found.ranges.items())
        ],
        filters=_filters(snapshot, found.conditions, keys),
        ratios=[
            ReadRatio(
                column=r.column,
                position=r.position,
                numerator=_counted(snapshot, r.numerator),
                denominator=_counted(snapshot, r.denominator),
            )
            for r in ratios(sql)
        ],
    )
    read._ruled = tuple(_ruled(snapshot, read.rules or []))
    return read


def _counted(snapshot: KnowledgeSnapshot, counted: Counted) -> ReadCounted:
    """With the knowledge's labels, for the tables it holds (a name the SQL makes up, a
    CTE's, is said as it is)."""
    known = physical_ids(snapshot)
    table, name = column_parts(counted.column)
    held = known.get(table.lower())

    def table_of(name: str) -> ReadTable:
        found = known.get(name.lower())
        return (
            ReadTable(id=found, label=table_label(snapshot, found))
            if found
            else ReadTable(id=name, label=name)
        )

    return ReadCounted(
        aggregation=counted.aggregation,
        column=f"{held}.{name}" if held else counted.column,
        column_label=labelled(snapshot, held, name) if held else name,
        tables=[table_of(t) for t in counted.tables],
        rows_from=table_of(counted.rows_from) if counted.rows_from else None,
        condition=counted.condition,
        sql=counted.sql,
    )


def _filters(
    snapshot: KnowledgeSnapshot, conditions: Iterable[Condition], keys: set[str]
) -> list[ReadFilter]:
    ruled = {
        f"{t.id}.{c.name}".lower()
        for t in snapshot.tables
        for c in t.columns
        if c.excludes_rows_when
    }
    joined = {
        f"{j.parent_table}.{column}".lower()
        for j in snapshot.joins
        for column, _ in j.parent_conditions
    }
    defined = {
        (f"{m.table}.{f.column}".lower(), f.op, tuple(_values(f.value)))
        for m in snapshot.metrics
        for f in m.filters
    }
    found = []
    for column, op, values in conditions:
        if column in keys or column in ruled or column in joined:
            continue
        if (column, op, tuple(values)) in defined:
            continue
        table, name = column_parts(column)
        found.append(
            ReadFilter(
                table=table,
                column=name,
                column_label=labelled(snapshot, table, name),
                op=op,
                values=list(values),
            )
        )
    return found


def _join(snapshot: KnowledgeSnapshot, a: str, b: str) -> ReadJoin:
    for join in snapshot.joins:
        for child, parent in join.pairs:
            pair = (f"{join.child_table}.{child}".lower(), f"{join.parent_table}.{parent}".lower())
            if pair in {(a.lower(), b.lower()), (b.lower(), a.lower())}:
                return ReadJoin(child=pair[0], parent=pair[1], join=join.id)
    return ReadJoin(child=a, parent=b)


def _rules(notes: list[Note]) -> list[ReadRule]:
    found: list[ReadRule] = []
    for n in notes:
        params = {k: v for k, v in n.params.items() if isinstance(v, str)}
        if n.code == "rows.excluded":
            rule = ReadRule(
                how="excluded",
                table=params.get("table_id", ""),
                column=params.get("column_id", ""),
                column_label=params.get("column", ""),
                value=params.get("value", ""),
            )
        elif n.code == "rows.inherited":
            rule = ReadRule(
                how="inherited",
                table=params.get("table_id", ""),
                table_label=params.get("table", ""),
                value=params.get("rule", ""),
            )
        elif n.code == "rows.hidden_rule":
            rule = ReadRule(how="hidden")
        else:
            continue
        if rule not in found:
            found.append(rule)
    return found


def _ruled(snapshot: KnowledgeSnapshot, rules: Iterable[ReadRule]) -> Iterator[str]:
    """The columns `rules` leave rows out by, by every name of their tables: SQL writes no
    table's id. A parent's rule is said with no column (rows.inherited): those of its table
    that pass down."""
    tables = {t.id: t for t in snapshot.tables}
    for rule in rules:
        if rule.how == "hidden" or (table := tables.get(rule.table)) is None:
            continue
        columns = [rule.column] if rule.column else [c.name for c in entity_rules(table)]
        for name in table_names(table):
            yield from (f"{name}.{column}" for column in columns)


def _period(
    snapshot: KnowledgeSnapshot, column: str, start: str | None, end: str | None, notes: list[Note]
) -> ReadPeriod:
    table, key = column_parts(column)
    label = table_label(snapshot, table)
    how = ""
    for n in notes:
        if n.code not in PERIOD_CODES:
            continue
        named = n.params.get("table"), n.params.get("tables")
        if named == (None, None) and not how:
            how = n.code  # said of the question's whole read (period.whole, period.latest)
        elif label in (named[0], *(str(named[1] or "").split(", "))):
            how = n.code
            break
    return ReadPeriod(table=table, key=key, start=start, end=end, how=how)


def _values(value: object) -> list[str]:
    return [str(v) for v in value] if isinstance(value, list) else [str(value)]
