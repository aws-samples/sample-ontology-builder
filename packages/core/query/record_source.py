"""Explicit record-list source contracts, scoped to one request and its approved family.

The contract proves supported driving sources, not complete coverage, unique identities,
correct business filters, or records beyond a cap. Unknown SQL shapes remain unverified.
"""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

import sqlglot
from sqlglot import exp

from core.knowledge.identifiers import physical_ids
from core.knowledge.model import KnowledgeSnapshot
from core.query.path import Path, PathAnswer, StatedPeriod

if TYPE_CHECKING:
    from core.query.spec import QuerySpec

UNVERIFIED = "records.population_unverified"
REQUIRED = "records.source_required"
MISSING = "기록 목록에는 records_from.table로 어떤 테이블의 기록을 조회하는지 명시해야 합니다."
FORBIDDEN = "집계·인사·확인 질문에는 records_from을 null로 두세요."


@dataclass(frozen=True)
class RecordPopulation:
    anchor: str
    tables: tuple[str, ...]


_required: ContextVar[tuple[str, RecordPopulation] | None] = ContextVar(
    "required_record_source", default=None
)


def public_message(code: str = UNVERIFIED) -> str:
    from core.query.refusals import KO

    return KO[code]


class PopulationUnverified(ValueError):
    """Its technical message is for model repair; public_message is for the reader."""

    @property
    def public_message(self) -> str:
        return public_message()


def _refuse(detail: str) -> PopulationUnverified:
    return PopulationUnverified(
        f"[{UNVERIFIED}] {detail}. Use the declared record table directly as FROM, "
        "optional values through LEFT JOIN, and related-record conditions through EXISTS. "
        "For approved family members, use one guarded SELECT per member, combined by UNION ALL."
    )


def lists_records(spec: QuerySpec) -> bool:
    """The spec's shape is a plain record list (dimensions, no measure, window or funnel),
    whether it answers or not: a question back or a refusal of one names the records the
    question lists, the base the paths after it are held to."""
    return bool(spec.dimensions and not spec.measures and spec.over is None and spec.funnel is None)


def record_list(spec: QuerySpec) -> bool:
    return bool(spec.answerable and lists_records(spec))


def population_for(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> RecordPopulation:
    from core.query.plan.combined import combined_view
    from core.query.plan.errors import PlanRefusal

    if spec.records_from is None:
        raise _refuse("Missing record source")
    try:
        _, members = combined_view(snapshot, spec)
        table = snapshot.table(spec.records_from.table)
    except (PlanRefusal, StopIteration) as error:
        raise _refuse("The requested family expansion is not verified") from error
    return RecordPopulation(
        table.id, tuple(member.id for member in members.get(table.id, (table,)))
    )


@contextmanager
def required_records(project_id: str, table: str, members: Sequence[str] = ()) -> Iterator[None]:
    population = RecordPopulation(table, tuple(dict.fromkeys(members or (table,))))
    token = _required.set((project_id, population))
    try:
        yield
    finally:
        _required.reset(token)


def population_paths(
    paths: Sequence[Path], project_id: str, table: str, members: Sequence[str] = ()
) -> tuple[Path, ...]:
    """Only the existing direct SQL path can carry this new explicit contract."""

    def wrapped(path: Path) -> Path:
        def run(
            question: str, snapshot: KnowledgeSnapshot, periods: tuple[StatedPeriod, ...]
        ) -> PathAnswer:
            with required_records(project_id, table, members):
                return path.run(question, snapshot, periods)

        return replace(path, run=run)

    return tuple(wrapped(path) for path in paths if path.engine == "direct")


def _requested(snapshot: KnowledgeSnapshot) -> RecordPopulation | None:
    required = _required.get()
    if required is None:
        return None
    project_id, population = required
    if project_id != snapshot.project_id:
        raise _refuse("The record contract belongs to another project")
    return population


def population_payload(snapshot: KnowledgeSnapshot) -> dict[str, object]:
    population = _requested(snapshot)
    if population is None:
        return {}
    by_id = {table.id: table for table in snapshot.tables}
    if any(table not in by_id for table in (population.anchor, *population.tables)):
        raise _refuse("A required record source is outside the visible catalog")
    anchor = by_id[population.anchor]
    return {
        "records_from": {
            "table": f"{anchor.database}.{anchor.name}",
            "catalog_id": anchor.id,
            "required_members": [
                {"table": f"{by_id[key].database}.{by_id[key].name}", "catalog_id": key}
                for key in population.tables
            ],
        },
        "record_population_rule": (
            "Preserve every required record source. Use its table directly as FROM; "
            "optional related columns use LEFT JOIN and related-record filters use EXISTS. "
            "Never replace the source with a child/history table or "
            "one member of an approved family. "
            "For multiple required members, UNION ALL one simple SELECT per member exactly once. "
            "No CTE, source subquery, scalar subquery in WHERE, sampling, "
            "SEMI/ANTI/RIGHT/FULL JOIN, "
            "HAVING, or outer aggregate. Plain GROUP BY, DISTINCT and the normal cap are allowed; "
            "they do not establish complete coverage or one result per entity."
        ),
    }


def verify_requested_population(snapshot: KnowledgeSnapshot, sql: str) -> None:
    population = _requested(snapshot)
    if population is not None:
        verify_population(snapshot, sql, population.anchor, population.tables)


def _physical(table: exp.Table) -> str:
    return ".".join(part for part in (table.catalog, table.db, table.name) if part).lower()


def _plain_table(table: exp.Expr) -> bool:
    return isinstance(table, exp.Table) and not any(
        value for key, value in table.args.items() if key not in {"this", "db", "catalog", "alias"}
    )


_VIEW_PARTS = {"expressions", "from_", "where"}


def _read_table(node: exp.Expr) -> exp.Table | None:
    """The table a FROM or LEFT JOIN item reads all of or a filtered part of: a plain table,
    or one table filtered in a derived table of its own columns (protect_row_policies
    writes a table's row rule so). A derived table cannot reach the outer rows, so its
    filter narrows only that table's rows, as an outer filter on it would."""
    if _plain_table(node):
        assert isinstance(node, exp.Table)
        return node
    if not isinstance(node, exp.Subquery) or not isinstance(node.this, exp.Select):
        return None
    if any(value for key, value in node.args.items() if key not in {"this", "alias"}):
        return None
    view = node.this
    if any(value for key, value in view.args.items() if key not in _VIEW_PARTS):
        return None
    origin = view.args.get("from_")
    inner = origin.this if origin is not None else None
    if not isinstance(inner, exp.Table) or not _plain_table(inner):
        return None
    if not all(isinstance(item, exp.Column | exp.Star) for item in view.expressions):
        return None
    if view.find(exp.AggFunc) is not None:
        return None
    where = view.args.get("where")
    for nested in where.find_all(exp.Select) if where is not None else ():
        exists = nested.find_ancestor(exp.Exists)
        if exists is None or exists.find_ancestor(exp.Select) is not view:
            return None
    return inner


def _branches(tree: exp.Expr) -> list[exp.Select]:
    if isinstance(tree, exp.Select):
        return [tree]
    if (
        isinstance(tree, exp.Union)
        and tree.args.get("distinct") is False
        and not tree.args.get("with_")
    ):
        return [*_branches(tree.this), *_branches(tree.expression)]
    raise _refuse("Only simple SELECT branches and UNION ALL are verified")


def _driver(snapshot: KnowledgeSnapshot, tree: exp.Select, known: dict[str, str]) -> str:
    if any(
        tree.args.get(key) is not None for key in ("with_", "having", "qualify", "into", "sample")
    ):
        raise _refuse("Unsupported outer query shape")
    origin = tree.args.get("from_")
    source = origin.this if origin is not None else None
    driver = _read_table(source) if source is not None else None
    if source is None or driver is None:
        raise _refuse("FROM is not a direct unsampled table")
    table_id = known.get(_physical(driver))
    if table_id is None:
        raise _refuse("The driving table is unknown or ambiguous")
    by_id = {table.id: table for table in snapshot.tables}
    table = by_id[table_id]
    joins = tree.args.get("joins") or []
    joined_columns: set[str] = set()
    for join in joins:
        if (
            join.args.get("side") != "LEFT"
            or (join.args.get("kind") or "") not in {"", "OUTER"}
            or join.args.get("method")
            or (read := _read_table(join.this)) is None
        ):
            raise _refuse("A join may remove or replace driving records")
        joined = by_id.get(known.get(_physical(read), ""))
        if joined is None or joined.source_id != table.source_id:
            raise _refuse("A joined table is outside the verified source")
        joined_columns.update(column.name.lower() for column in joined.columns)
    if any(aggregate.find_ancestor(exp.Select) is tree for aggregate in tree.find_all(exp.AggFunc)):
        raise _refuse("An outer aggregate replaces the record list")
    where = tree.args.get("where")
    if where is None:
        return table_id
    for nested in where.find_all(exp.Select):
        exists = nested.find_ancestor(exp.Exists)
        if exists is None or exists.find_ancestor(exp.Select) is not tree:
            raise _refuse("Only explicit EXISTS subqueries are verified in record filters")
    base_alias = source.alias_or_name.lower()
    base_columns = {column.name.lower() for column in table.columns}
    for column in where.find_all(exp.Column):
        if column.find_ancestor(exp.Select) is not tree:
            continue
        if column.table:
            if (
                column.table.lower() != base_alias
                or (column.db and column.db.lower() != driver.db.lower())
                or (column.catalog and column.catalog.lower() != driver.catalog.lower())
            ):
                raise _refuse("A related-value WHERE condition makes an optional join required")
        elif column.name.lower() not in base_columns or column.name.lower() in joined_columns:
            raise _refuse("An outer filter column has no unambiguous driving table")
    return table_id


def verify_population(
    snapshot: KnowledgeSnapshot, sql: str, requested: str, members: Sequence[str] = ()
) -> None:
    """Prove all approved driving sources, without treating unknown classification as success."""
    required = tuple(dict.fromkeys(members or (requested,)))
    known = physical_ids(snapshot)
    by_id = {table.id: table for table in snapshot.tables}
    if any(table not in by_id for table in (requested, *required)):
        raise _refuse("A required record source is outside the visible catalog")
    try:
        statements = sqlglot.parse(sql, dialect="trino")
    except (sqlglot.errors.ParseError, sqlglot.errors.TokenError) as error:
        raise _refuse("The SQL structure could not be read") from error
    if len(statements) != 1 or statements[0] is None:
        raise _refuse("Expected one SELECT statement")
    tree = statements[0]
    branches = _branches(tree)
    if len(required) == 1 and not isinstance(tree, exp.Select):
        raise _refuse("A single record source must have one SELECT branch")
    actual = [_driver(snapshot, branch, known) for branch in branches]
    if len(actual) != len(required) or set(actual) != set(required):
        raise _refuse("The SQL does not read every required record source exactly once")
