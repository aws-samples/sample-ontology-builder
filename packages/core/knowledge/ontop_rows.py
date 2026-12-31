"""The rows each table's class holds in the Ontop mapping: those its rules keep, each one
subject named by its counted key. One definition, read by the mapping, by the database
metadata Ontop translates with, and by the step that makes Ontop's SQL runnable.

Ontop reads R2RML under RDF set semantics: a subject IRI is one row, and whatever the
mapping gives it is merged. Two rows sharing an IRI become one (a sum counts them
once), and a row whose IRI takes a NULL is no row at all. So a table is in the mapping
only when its key was counted unique (`key_verified`), and the IRI is built from the
key's parts as the count read them (a NULL part as ''): rows the count told apart, the
IRI tells apart. A table whose key was not counted is left out: no SQL on Athena names
one of its rows twice alike.

The rules no figure counts (a table's own exclusions, those it inherits from what its
rows belong to) are the compiler's, knowledge/sql.py: here they are the rows view each
class reads, so an answer through Ontop leaves out what the compiler's does, whatever
SPARQL the model writes.

Ontop cannot take such a view as it is: it translates offline (no database to ask a
view's columns), and it unfolds a view it parses into its base table, losing any key
declared on a column the view computes (it then joins the table to itself for each
property read). So each table is declared to Ontop as a relation of its own, in a
schema naming the knowledge version (`relation_schema`), with the view's columns and
the key on them; Ontop's SQL reads those relations, and `expand` puts each view in the
place of its relation before the SQL runs.
"""

import hashlib
import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta

import sqlglot
from sqlglot import exp

from core.knowledge.join_scope import holds_on_newest
from core.knowledge.model import JoinKnowledge, KnowledgeSnapshot, TableKnowledge
from core.knowledge.sql import (
    JoinDayMismatch,
    PartitionRead,
    aligned_days,
    column_type,
    coverage,
    day_format,
    exclusions,
    inherited_exclusion_conditions,
    newest_partition,
    partition_pin,
    typed,
)
from core.query.exact_numbers import DECIMAL, NumberKinds, column_types
from core.query.number_texts import as_numbers, in_digits, texts
from core.sqltree import DIALECT, Names, all_of, cast, fragment, read_instead, render
from core.sqltree import column as col
from core.sqltree import table as table_ref

log = logging.getLogger(__name__)

# The mapping's form, published beside it (MAPPING_FORMAT_FILE; none: form 1): 1, each
# class reads its table as it is; 2, each reads its table's rows view, a relation of its
# own that `expand` replaces; 3, joins aligned by date meet on the views' day columns
# and others into a dated parent its newest relation; 4, a join into a table the mapping
# cannot hold reads its via relation. A release answers through Ontop
# the forms it reads; one rolled back to must read every active version's
# (scripts/rollback_to.py checks).
MAPPING_FORMAT = 4
WRITES_MAPPING_FORMATS = (4, 5)
READS_MAPPING_FORMATS = (1, 2, 3, 4, 5)
MAPPING_FORMAT_FILE = "mapping-format.json"


def mapping_format(snapshot: KnowledgeSnapshot) -> int:
    return 5 if snapshot.identifier_format == "scoped-v1" else 4


class ExpandError(ValueError):
    """Ontop's SQL names a relation this knowledge does not declare: written for another
    version of it, or not by this mapping."""


def relation_schema(snapshot: KnowledgeSnapshot) -> str:
    return f"knoria_rows_v{snapshot.version:04d}"


def relation_name(table: TableKnowledge) -> str:
    return table.id.replace(".", "__")


def mapped(table: TableKnowledge) -> bool:
    """Whether the table is in the mapping: its rows can each be named by a counted key."""
    return table.key_verified and bool(table.key_columns)


def mapped_tables(snapshot: KnowledgeSnapshot) -> list[TableKnowledge]:
    return [t for t in snapshot.tables if mapped(t)]


def _named_apart(prefix: str, parts: list[str], taken: set[str]) -> list[tuple[str, str]]:
    found = []
    for index, part in enumerate(parts):
        name = f"{prefix}_{index}"
        while name in taken:
            name = f"_{name}"
        taken.add(name)
        found.append((name, part))
    return found


def key_columns(table: TableKnowledge) -> list[tuple[str, str]]:
    """(the view's column, the key column it is made of) for each part of the table's
    key: named apart from every column the table has."""
    return _named_apart(
        "knoria_key", list(table.key_columns), {c.name.lower() for c in table.columns}
    )


def who_columns(table: TableKnowledge) -> list[tuple[str, str]]:
    """(the view's column, the identifier it is made of) for each identifier the table
    says who a row is in another of, where it is empty by group (row_identity.who):
    named apart from the table's columns and its key's. Every reading of the identifier
    the mapping gives (its property, the instance a row names, a join) reads it, so a
    count of distinct values over it counts persons: the rows of the empty marker are
    each the person their other identifier names, never one."""
    from core.knowledge.row_identity import row_identity_of

    taken = {c.name.lower() for c in table.columns} | {n for n, _ in key_columns(table)}
    ids = [c.name for c in table.columns if row_identity_of(table, c.name) is not None]
    return _named_apart("knoria_who", ids, taken)


def _who_read(table: TableKnowledge) -> list[tuple[str, str]]:
    """Those of `who_columns` the rows can be read with. In the view of a person kept from the
    identifier that says who some rows are, none is: a query reading it is refused (`expand`), and
    one that asks nothing of who the rows are is not."""
    from core.knowledge.row_identity import withheld

    return [(name, column) for name, column in who_columns(table) if not withheld(table, column)]


def read_as(table: TableKnowledge, column: str) -> str:
    """The view's column the mapping reads `column` of the table as: who each row is
    where the table knows it (who_columns), else the column itself."""
    return next((name for name, c in who_columns(table) if c == column), column)


def mapped_joins(snapshot: KnowledgeSnapshot) -> list[JoinKnowledge]:
    """The joins the mapping holds: between mapped tables, and, aligned by date, only
    with both days written alike (knowledge/sql.py aligned_days); one that is not would
    meet no row, so it is left out, said with its code."""
    mapped = {t.id: t for t in mapped_tables(snapshot)}
    kept = []
    for join in snapshot.joins:
        child, parent = mapped.get(join.child_table), mapped.get(join.parent_table)
        if child is None or parent is None:
            continue
        if join.verification and join.verification.project_id != snapshot.project_id:
            continue
        if not _verified_mapping(join, child, parent):
            continue
        if join.aligned_on:
            try:
                aligned_days(join, child, parent)
            except JoinDayMismatch as error:
                log.warning("%s join=%s", error.code, join.id)
                continue
        kept.append(join)
    return kept


def via_joins(snapshot: KnowledgeSnapshot) -> list[JoinKnowledge]:
    """The joins from a mapped table into one the mapping cannot hold (no counted key),
    whose parent key the join's measurement found unique where the join reads it (its
    code group, its day): the parent is read through each of them alone, its row named
    by the join's key, as a target and never as a class. The textbook identity of a code
    dictionary, (group, code), does not hold on the tables this is for: their stated
    grain was counted and repeats; within each joined group the join's key does not."""
    mapped = {t.id for t in mapped_tables(snapshot)}
    tables = {t.id: t for t in snapshot.tables}
    kept = []
    for join in snapshot.joins:
        if join.child_table not in mapped or join.parent_table in mapped:
            continue
        if join.parent_table not in tables or join.parent_unique is not True:
            continue
        if join.verification and join.verification.project_id != snapshot.project_id:
            continue
        if not _verified_mapping(join, tables[join.child_table], tables[join.parent_table]):
            continue
        if join.aligned_on:
            try:
                aligned_days(join, tables[join.child_table], tables[join.parent_table])
            except JoinDayMismatch as error:
                log.warning("%s join=%s", error.code, join.id)
                continue
        kept.append(join)
    return kept


def _verified_mapping(join: JoinKnowledge, child: TableKnowledge, parent: TableKnowledge) -> bool:
    from core.knowledge.row_identity import row_identity_of
    from core.query.join_contract import VERSION, comparison_supported, signature

    proof = join.verification
    if proof is None:
        return True
    if proof.source_id != child.source_id or proof.source_id != parent.source_id:
        return False
    # A global mapping cannot turn a three-day proof into an all-history guarantee.
    if join.aligned_on or not proof.parent_complete:
        return False
    if proof.contract != VERSION or proof.signature != signature(
        join.pairs, join.parent_conditions
    ):
        return False
    if not holds_on_newest(join, parent):
        return False
    child_types = {c.name: c.type for c in child.columns}
    parent_types = {c.name: c.type for c in parent.columns}
    if any(
        not comparison_supported(child_types.get(c, ""), parent_types.get(p, ""))
        for c, p in join.pairs
    ):
        return False
    if any(row_identity_of(child, c) or row_identity_of(parent, p) for c, p in join.pairs):
        return False
    return all(
        next((c.type for c in child.columns if c.name == name), None) == kind
        for name, kind in proof.child_types.items()
    ) and all(
        next((c.type for c in parent.columns if c.name == name), None) == kind
        for name, kind in proof.parent_types.items()
    )


VIA = "$via$"


def via_relation_name(join: JoinKnowledge) -> str:
    """The relation of a join's parent as the join reads it; "$" is in no catalog name."""
    digest = hashlib.sha1(join.id.encode(), usedforsecurity=False).hexdigest()[:12]
    return join.parent_table.replace(".", "__") + VIA + digest


def via_day(join: JoinKnowledge) -> str | None:
    """The view column of the parent's day an aligned via join meets on."""
    return "knoria_day" if join.aligned_on else None


def via_view_columns(snapshot: KnowledgeSnapshot, join: JoinKnowledge) -> list[str]:
    parent = snapshot.table(join.parent_table)
    day = via_day(join)
    return [*(c.name for c in parent.columns), *([day] if day else [])]


def via_view(
    snapshot: KnowledgeSnapshot,
    join: JoinKnowledge,
    columns: Iterable[str] | None = None,
    names: Names | None = None,
) -> exp.Select:
    """The parent's rows as the join reads them: its rules kept, in the join's code group,
    on the child row's day (aligned) or its newest partition (a dated parent not aligned);
    what the join's measurement found its key unique over."""
    names = names or Names()
    alias = names("t")
    parent = snapshot.table(join.parent_table)
    day = via_day(join)
    wanted = list(columns) if columns is not None else via_view_columns(snapshot, join)
    select: list[exp.Expression] = []
    for name in dict.fromkeys(wanted):
        if name == day and join.aligned_on:
            value = cast(col(alias, join.aligned_on[1]), "VARCHAR")
        else:
            value = col(alias, name)
        select.append(exp.alias_(value, name, quoted=True))
    view = exp.select(*(select or [exp.alias_(exp.Literal.number(1), "one")])).from_(
        table_ref(parent.database, parent.name, alias)
    )
    kept = all_of(
        [
            *exclusions(snapshot, parent, alias),
            *inherited_exclusion_conditions(snapshot, parent, alias, names),
            *(
                exp.EQ(this=col(alias, c), expression=typed(column_type(parent, c), v))
                for c, v in join.parent_conditions
            ),
            *(newest_partition(parent, alias) if met_on_newest(snapshot, join) else []),
        ]
    )
    return view.where(kept) if kept is not None else view


def day_columns(snapshot: KnowledgeSnapshot, table: TableKnowledge) -> list[tuple[str, str]]:
    """(the view's column, the date column it is made of) for each column a join aligned
    by date (JoinKnowledge.aligned_on) reads of the table, as text: the compiler joins a
    child row to its own day's parent row comparing the two as text too (knowledge/sql.py
    _joined). Named apart from the table's columns and its key's."""
    days = sorted(
        {
            j.aligned_on[0]
            for j in (*mapped_joins(snapshot), *via_joins(snapshot))
            if j.aligned_on and j.child_table == table.id
        }
        | {
            j.aligned_on[1]
            for j in mapped_joins(snapshot)
            if j.aligned_on and j.parent_table == table.id
        }
    )
    taken = {c.name.lower() for c in table.columns} | {n for n, _ in key_columns(table)}
    return _named_apart("knoria_day", days, taken)


def day_column(snapshot: KnowledgeSnapshot, table: TableKnowledge, column: str) -> str:
    return next(name for name, day in day_columns(snapshot, table) if day == column)


# A relation of a dated table read on its newest partition alone: what a join into it
# not aligned by date meets, as the compiler's does. "$" is in no catalog name.
NEWEST = "$newest"


def newest_relation_name(table: TableKnowledge) -> str:
    return relation_name(table) + NEWEST


def met_on_newest(snapshot: KnowledgeSnapshot, join: JoinKnowledge) -> bool:
    """Whether the join meets its parent on the parent's newest partition: a dated parent,
    not aligned by date (as the compiler joins it, knowledge/sql.py _joined)."""
    return bool(snapshot.table(join.parent_table).temporal_partition_keys) and not join.aligned_on


def newest_tables(snapshot: KnowledgeSnapshot) -> list[TableKnowledge]:
    """The mapped tables some join meets on their newest partition."""
    met = {j.parent_table for j in mapped_joins(snapshot) if met_on_newest(snapshot, j)}
    return [t for t in mapped_tables(snapshot) if t.id in met]


def _key_value(ref: exp.Expression) -> exp.Expression:
    """A key part as the count read it (verify._unique, link.key_sql): text, NULL as ''."""
    return fragment("COALESCE(CAST(:k AS VARCHAR), '')", k=ref)


def _computed(snapshot: KnowledgeSnapshot, table: TableKnowledge, alias: str):
    """The view's columns made of the table's: its key's parts, its aligned dates."""
    from core.knowledge.row_identity import who

    made = {name: _key_value(col(alias, key)) for name, key in key_columns(table)}
    made |= {name: cast(col(alias, day), "VARCHAR") for name, day in day_columns(snapshot, table)}
    made |= {name: who(table, column, lambda c: col(alias, c)) for name, column in _who_read(table)}
    return made


def view_columns(snapshot: KnowledgeSnapshot, table: TableKnowledge) -> list[str]:
    """Every column of the table's rows view: the table's own, then those made of them."""
    return [
        *(c.name for c in table.columns),
        *(n for n, _ in key_columns(table)),
        *(n for n, _ in day_columns(snapshot, table)),
        *(n for n, _ in _who_read(table)),
    ]


def rows_view(
    snapshot: KnowledgeSnapshot,
    table: TableKnowledge,
    columns: Iterable[str] | None = None,
    names: Names | None = None,
    newest: bool = False,
    pin: Pin | None = None,
) -> exp.Select:
    """The rows of the table's class: the table's rows its rules keep, with its key's
    parts as the IRI reads them. `columns`: the view's columns a query reads (default
    every one); `names`: the aliases of the query it goes into; `newest`: its newest
    partition alone (as the knowledge says it now)."""
    names = names or Names()
    alias = names("t")
    made = _computed(snapshot, table, alias)
    wanted = list(columns) if columns is not None else view_columns(snapshot, table)
    select: list[exp.Expression] = []
    for name in dict.fromkeys(wanted):
        value = made[name] if name in made else col(alias, name)
        select.append(exp.alias_(value, name, quoted=True))
    # A query reading no column of it (a count of its rows) still reads its rows.
    view = exp.select(*(select or [exp.alias_(exp.Literal.number(1), "one")])).from_(
        table_ref(table.database, table.name, alias)
    )
    kept = all_of(
        [
            *exclusions(snapshot, table, alias),
            *inherited_exclusion_conditions(snapshot, table, alias, names),
            *(newest_partition(table, alias) if newest else []),
            *(_pinned(table, pin, alias) if pin is not None else []),
        ]
    )
    return view.where(kept) if kept is not None else view


class _Fresh(Names):
    """Aliases none of `taken` (the names Ontop's query already uses)."""

    def __init__(self, taken: set[str]) -> None:
        super().__init__()
        self._taken = taken

    def __call__(self, prefix: str) -> str:
        while True:
            name = super().__call__(prefix)
            if name.lower() not in self._taken:
                self._taken.add(name.lower())
                return name


@dataclass(frozen=True)
class TableAsk:
    """What a SPARQL asks of one dated table's days: the comparisons of its date columns
    with values that hold for every row the table gives ((column, op, value); a triple's
    fixed value as "="), or None when some row the table gives is bounded by none, or by
    what cannot be read so (a bound under ||, !, NOT EXISTS, MINUS, OPTIONAL, another
    subquery, !=, or between two variables): a pin that narrows past a row loses it
    silently, one too wide costs bytes. And whether it groups by one of the table's date
    columns or what is made of one (a month of it): a time grain, by that column."""

    table: str
    bounds: tuple[tuple[str, str, str], ...] | None = None
    # The date columns it groups by (a time grain), itself or through what is made of it.
    grains: tuple[str, ...] = ()
    # Whether anything compares its days at all (SUBSTR(?d, 1, 7) = "2026-07" too): a
    # question with no period is read by the rule for none; one whose period cannot be
    # read as bounds is not pinned.
    compared: bool = False
    # Reached through a join (the object of a join property): read as the join reads
    # it (its row of the child row's day, or its newest), never pinned for the question.
    joined: bool = False


@dataclass(frozen=True)
class Pin:
    """Which partitions of a table are read, and what the answer says of it: ranges
    (partition column, low, high; None: open), in the values the column holds."""

    ranges: tuple[tuple[str, str | None, str | None], ...] = ()
    note: str | None = None
    params: tuple[tuple[str, str], ...] = ()
    # How far the data holds the days asked (knowledge/sql.py coverage), when not all.
    covered: tuple[str, tuple[tuple[str, str], ...]] | None = None


def _partition_value(table: TableKnowledge, key: str, day: date) -> str | None:
    form = day_format(table, key)
    if form == "iso_date":
        return day.isoformat()
    if form == "compact_date":
        return day.strftime("%Y%m%d")
    return None


def _read_pin(table: TableKnowledge, key: str, read: PartitionRead) -> Pin:
    """knowledge/sql.py partition_pin's reading as the view's pin, with its note's values."""
    label = table.label or table.id
    params: tuple[tuple[str, str], ...] = ()
    if read.note == "period.partition_lag":
        params = (("table", label), ("before", str(read.before)), ("after", str(read.after)))
    elif read.note == "period.lag_unmeasured":
        params = (("table", label),)
    elif read.note == "period.partition_other":
        params = (("tables", label),)
    elif read.note == "period.latest":
        params = (("latest", ", ".join(f"{k}={v}" for k, v in table.latest_partition.items())),)
    if read.start is None or read.end is None:
        return Pin((), read.note, params)
    low, high = (_partition_value(table, key, d) for d in (read.start, read.end))
    # A partition written in a form not told: read every one rather than miss a row.
    ranges = ((key, low, high),) if low is not None and high is not None else ()
    return Pin(ranges, read.note, params)


def _day(value: str) -> date | None:
    text = value.strip()
    for size, pattern in ((10, "%Y-%m-%d"), (8, "%Y%m%d")):
        try:
            return datetime.strptime(text[:size], pattern).date()
        except ValueError:
            continue
    return None


def pin_for(table: TableKnowledge, asked: TableAsk) -> Pin | None:
    """The table's pin for what the SPARQL asks of its days (query/sparql.py
    asked_periods): its bounds as a period of days, widened to whole days (a pin may be
    wide, never narrow); none when its days are compared but no bound holds for every
    row; the rule for no period when they are not compared. A table reached through a
    join is read as the join reads it: not pinned."""
    if asked.joined:
        return None
    if not table.temporal_partition_keys:
        return None
    key = table.temporal_partition_keys[0]
    if not asked.compared:
        grain = bool(asked.grains) and (table.role != "snapshot" or key in asked.grains)
        return _read_pin(table, key, partition_pin(table, key, [], None, grain))
    if not asked.bounds:
        return None
    column = next((c for c, _, _ in asked.bounds if c == key), asked.bounds[0][0])
    low: date | None = None
    high: date | None = None
    # The days asked, each bound read exactly (< 2026-08-01 asks up to 07-31): what the
    # answer says of the data's coverage; the pin itself may be wider.
    first: date | None = None
    last: date | None = None
    for c, op, value in asked.bounds:
        if c != column:
            continue
        day = _day(value)
        if day is None:
            return None
        if op in (">", ">=", "="):
            low = day if low is None else max(low, day)
            exact = day + timedelta(days=1) if op == ">" else day
            first = exact if first is None else max(first, exact)
        if op in ("<", "<=", "="):
            high = day if high is None else min(high, day)
            exact = day - timedelta(days=1) if op == "<" else day
            last = exact if last is None else min(last, exact)
    # An open end is the table's own end, as measured; not known, not pinned.
    low = low or _day(table.earliest_partition.get(key, ""))
    high = high or _day(table.latest_partition.get(key, ""))
    if low is None or high is None:
        return None
    pin = _read_pin(table, key, partition_pin(table, key, [column], (low, high)))
    covered = (
        coverage(
            first,
            last,
            _day(table.latest_partition.get(key, "")),
            _day(table.earliest_partition.get(key, "")),
        )
        if first is not None and last is not None
        else None
    )
    if covered is None:
        return pin
    code, values = covered
    return replace(pin, covered=(code, tuple(values.items())))


def _pinned(table: TableKnowledge, pin: Pin, alias: str) -> list[exp.Expression]:
    found: list[exp.Expression] = []
    for key, low, high in pin.ranges:
        kind = column_type(table, key)
        if low is not None:
            found.append(exp.GTE(this=col(alias, key), expression=typed(kind, low)))
        if high is not None:
            found.append(exp.LTE(this=col(alias, key), expression=typed(kind, high)))
    return found


@dataclass(frozen=True)
class Expanded:
    """Ontop's SQL made runnable, the tables whose rows views it reads, and what their
    pins say (note codes with their values)."""

    sql: str
    tables: tuple[TableKnowledge, ...] = ()
    notes: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = ()


# Ontop's type for an xsd:decimal. Two multiplied have a scale of 36, which overflows.
_ONTOP_DECIMAL = "DECIMAL(38, 18)"


def _numbers_read(tree: exp.Expr, given: list[exp.Expr], snapshot: KnowledgeSnapshot) -> bool:
    """Ontop's numbers read as the data writes them: those it gives as texts (`given`:
    number_texts.texts) as the numbers they are, and in digits in a text that stays one
    (query/number_texts.py), its decimals as the values they cast (_decimals_kept). Read on
    the SQL as it runs, each relation its rows view. Whether anything changed."""
    columns = column_types(snapshot)
    changed, stay = as_numbers(given, NumberKinds(tree, columns)) if given else (False, [])
    changed = _decimals_kept(tree, columns) or changed
    return (bool(stay) and in_digits(stay, NumberKinds(tree, columns))) or changed


def _decimals_kept(tree: exp.Expr, columns: Mapping[str, Mapping[str, str]]) -> bool:
    """Ontop's decimals (DECIMAL(38, 18)) each as the value it casts is: a decimal its own
    decimal, exact through to the answer's rows (its scale, not 18, so that two multiplied
    fit); a decimal divided or averaged, or any other value (an integer, a literal, one not
    known), a DOUBLE, as a decimal quotient keeps only its operands' scale. Whether anything
    changed."""
    found = tree.find_all(exp.Cast)
    casts = [c for c in found if c.to.sql(dialect=DIALECT).upper() == _ONTOP_DECIMAL]
    if not casts:
        return False
    kinds = NumberKinds(tree, columns)
    # Innermost first: a cast's value is read with the casts under it decided.
    for node in reversed(casts):
        value, above = node.this, node.parent
        while isinstance(above, exp.Paren):
            above = above.parent
        if kinds.kind(value) == DECIMAL and not isinstance(above, exp.Div | exp.Avg):
            simple = isinstance(value, exp.Column | exp.Func | exp.Paren)
            node.replace(value if simple else exp.Paren(this=value))
        else:
            node.set("to", exp.DataType.build("DOUBLE"))
    return True


def expand(
    sql: str, snapshot: KnowledgeSnapshot, asked: Mapping[str, TableAsk] | None = None
) -> Expanded:
    """Ontop's SQL with each relation of the mapping replaced by its rows view, reading
    only the columns the query reads of it, and on the partitions the question asks
    (`asked`: query/sparql.py asked_periods; the rule for periods, `pin_for`);
    ExpandError when it names a relation of another version, or one this knowledge does
    not map. SQL naming none is as it was. Its numbers are read as the data writes them
    (_numbers_read). Every join and condition it wrote is in what runs, or it is no answer:
    a view takes one relation's place and nothing else, and an SQL that lost one counts
    other rows without a word."""
    tree = sqlglot.parse_one(sql, dialect=DIALECT)
    written = list(tree.find_all(exp.Join, exp.Where, exp.Having))
    given = texts(tree)
    ours = relation_schema(snapshot).lower()
    tables = {relation_name(t).lower(): (t, False) for t in mapped_tables(snapshot)}
    tables |= {newest_relation_name(t).lower(): (t, True) for t in newest_tables(snapshot)}
    vias = {via_relation_name(j).lower(): j for j in via_joins(snapshot)}
    found = [t for t in tree.find_all(exp.Table) if t.db.lower().startswith("knoria_rows_v")]
    if not found:
        return Expanded(render(tree) if _numbers_read(tree, given, snapshot) else sql)
    taken = {i.name.lower() for i in tree.find_all(exp.Identifier)}
    names = _Fresh(taken)
    read_tables: dict[str, TableKnowledge] = {}
    said: dict[tuple[str, tuple[tuple[str, str], ...]], None] = {}
    for relation in found:
        if relation.db.lower() != ours:
            raise ExpandError(
                f"Ontop의 SQL이 지식 v{snapshot.version}이 아닌 {relation.db}의 매핑으로 "
                "번역됐습니다."
            )
        via = vias.get(relation.name.lower())
        if relation.name.lower() not in tables and via is None:
            raise ExpandError(f"Ontop의 SQL이 매핑에 없는 {relation.name}을(를) 읽습니다.")
        alias = relation.alias_or_name
        scope = relation.parent_select
        read = [
            c.name
            for c in (scope.find_all(exp.Column) if scope is not None else [])
            if c.table.lower() == alias.lower()
        ]
        if via is not None:
            # A parent the mapping cannot hold, read as this join reads it.
            known = set(via_view_columns(snapshot, via))
            if unknown := sorted(set(read) - known):
                raise ExpandError(
                    f"Ontop의 SQL이 {via.parent_table}에 없는 컬럼을 읽습니다: {', '.join(unknown)}"
                )
            read_instead(via_view(snapshot, via, read, names), relation)
            continue
        table, newest = tables[relation.name.lower()]
        known = set(view_columns(snapshot, table))
        if unknown := sorted(set(read) - known):
            raise ExpandError(
                f"Ontop의 SQL이 {table.id}에 없는 컬럼을 읽습니다: {', '.join(unknown)}"
            )
        pin = (
            pin_for(table, asked[table.id]) if asked and table.id in asked and not newest else None
        )
        view = rows_view(snapshot, table, read, names, newest=newest, pin=pin)
        if pin is not None and pin.note:
            said[(pin.note, pin.params)] = None
        if pin is not None and pin.covered:
            said[pin.covered] = None
        read_instead(view, relation)
        read_tables[table.id] = table
    _numbers_read(tree, given, snapshot)
    here = {id(node) for node in tree.walk()}
    if any(id(node) not in here for node in written):
        raise ExpandError("Ontop의 SQL에 있던 조인이나 조건이 실행할 SQL에서 빠졌습니다.")
    return Expanded(render(tree), tuple(read_tables.values()), tuple(said))
