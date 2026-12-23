"""Check each metric against the source before it is published.

Every metric's SQL goes through the engine's EXPLAIN, which plans the query
without reading data. A filter value the profile sample never showed is looked
up in the newest partition; found, the doubt is lifted, not found, it stays.

Each table's row key (the grain the model stated, plus the temporal partition
keys) is counted on the newest partition: rows against distinct keys. So are the
columns said to identify a concept, when they are not the key: counted unique, the
table's rows are that concept's instances. So is a key struct an importer flattened into
columns beside its own row key (a document's `_id`): counted unique, it is the table's
composite business key (unique_sets).

A check the engine turned away (athena QueryFailed.transient, after retrying) is no
verdict: the metric or the table says it as `unverified`, and carry_unverified holds the
previous version's finding for it until the next analysis counts it.
"""

import threading
from collections.abc import Callable, Sequence
from concurrent.futures import Future, ThreadPoolExecutor, wait

from pydantic import BaseModel, ConfigDict
from sqlglot import exp

from core.analysis.athena import QueryFailed, QueryResult
from core.analysis.interpret import TIME_COLUMN_PROBLEM
from core.analysis.link_columns import _KEY_TYPES
from core.analysis.link_relationships import (
    CODES_ALONE,
    LOW_CARDINALITY_PARENT,
    PARENTS_ALIKE,
    SHORT_NAME,
    Relationship,
)
from core.analysis.link_struct_keys import struct_keys
from core.analysis.unseen import absent_problem, flagged_values, unseen_values
from core.knowledge.assemble import measured_join
from core.knowledge.concepts import uniqueness_candidates
from core.knowledge.edit import EditError, check_denominator, check_metric
from core.knowledge.model import (
    ColumnKnowledge,
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
)
from core.knowledge.references import MISSING_DENOMINATOR
from core.knowledge.sql import (
    DenominatorMissing,
    JoinDayMismatch,
    LiteralError,
    RuleOnly,
    condition,
    metric_sql,
    newest_partition,
    rule_only,
    with_row_rules,
)
from core.sources.json_files import PARENT_ID, POSITION, ROW_ID, SYSTEM
from core.sqltree import all_of, render
from core.sqltree import table as table_ref

# The problem a metric with no verdict and none held for it shows, a release that reads
# no `unverified` included: a code, "verify.unverified: <the engine's reason>", said in
# the reader's language by the web (lib/problems.ts).
UNVERIFIED = "verify.unverified"
# Both are derived from the current snapshot, not permanent failures. metric_sql
# checks the reference again below; only an actual successful check can make it valid.
_REFERENCE_DIAGNOSTICS = (MISSING_DENOMINATOR, f"[{DenominatorMissing.code}]")


def _needs_verdict(metric: MetricKnowledge) -> bool:
    return any(p.startswith(_REFERENCE_DIAGNOSTICS) for p in metric.problems) or (
        metric.status == "invalid" and not metric.problems and not metric.unverified
    )


def plans_once(query: Callable[[str], QueryResult]) -> Callable[[str], QueryResult]:
    """`query`, each plan (EXPLAIN) asked of the source once however many ask for it:
    two metrics computing alike, or one checked again after its words were edited, plan
    one SQL. The answer, or the failure, is each asker's: a plan that failed (after the
    publish's retries of a transient failure, athena.retrying) marks every metric of that SQL
    invalid by the same reason, as each one's own plan would have. Other queries pass
    through."""
    lock = threading.Lock()
    asked: dict[str, Future[QueryResult]] = {}

    def ask(sql: str) -> QueryResult:
        if not sql.startswith("EXPLAIN "):
            return query(sql)
        with lock:
            planned = asked.get(sql)
            mine = planned is None
            if planned is None:
                planned = asked[sql] = Future()
        if mine:
            try:
                planned.set_result(query(sql))
            except BaseException as error:
                planned.set_exception(error)
        return planned.result()

    return ask


def _count(table: TableKnowledge, where: list[exp.Expression]) -> str:
    query = exp.select("count(*)").from_(table_ref(table.database, table.name))
    return render(query.where(all_of(where)))


def _verify(
    snapshot: KnowledgeSnapshot, metric: MetricKnowledge, query: Callable[[str], QueryResult]
) -> MetricKnowledge:
    problems: list[str] = []
    unverified: list[str] = []
    # A value flagged unseen (or absent from the newest partition: a metric carried into a
    # later version has it counted again there, not kept as judged on an older one) is
    # known by the metric's own conditions, never read back from the problem's words.
    flagged = flagged_values(metric.problems, metric.filters)
    for problem in metric.problems:
        if problem.startswith(_REFERENCE_DIAGNOSTICS):
            continue
        if problem not in flagged:
            problems.append(problem)
            continue
        column, value = flagged[problem]
        table = snapshot.table(metric.table)
        try:
            where = [condition(table, column, "=", value)]
        except LiteralError as error:
            problems.append(f"필터 값이 컬럼 타입과 맞지 않음: {error}")
            continue
        sql = _count(table, [*where, *newest_partition(table)])
        try:
            found = int(query(sql).rows[0][0] or 0)
        except QueryFailed as error:
            if error.transient:
                unverified.append(str(error))
            else:
                problems.append(f"값 확인 실패: {error}"[:300])
            continue
        if found == 0:
            problems.append(absent_problem(column, value))
    try:
        query(f"EXPLAIN {metric_sql(snapshot, metric)}")
    except (JoinDayMismatch, DenominatorMissing, RuleOnly) as error:
        problems.append(f"[{error.code}] {error}")
    except LiteralError as error:
        problems.append(f"필터 값이 컬럼 타입과 맞지 않음: {error}")
    except QueryFailed as error:
        if error.transient:
            unverified.append(str(error))
        else:
            problems.append(f"SQL 계획 실패: {error}"[:300])
    if problems or not unverified:
        # A definite problem is the verdict whatever was turned away beside it.
        return metric.model_copy(
            update={
                "problems": problems,
                "status": "invalid" if problems else "valid",
                "unverified": None,
            }
        )
    reason = "; ".join(unverified)[:300]
    return metric.model_copy(
        update={"problems": [f"{UNVERIFIED}: {reason}"], "status": "invalid", "unverified": reason}
    )


def _counted_not_unique(table: TableKnowledge, sets: list[list[str]]) -> TableKnowledge:
    """`table` with `sets`, counted not to hold one value a row, among its counted_not_unique."""
    more = [s for s in sets if s not in table.counted_not_unique]
    if not more:
        return table
    return table.model_copy(update={"counted_not_unique": [*table.counted_not_unique, *more]})


def _turned_away(
    table: TableKnowledge, part: str, error: QueryFailed | None
) -> dict[str, dict[str, str]]:
    """The update saying `part` of `table` was not counted, the engine turning it away."""
    if error is None:
        return {}
    return {"unverified": {**table.unverified, part: str(error)[:300]}}


def row_key(table: TableKnowledge) -> list[str]:
    names = {c.name for c in table.columns}
    grain = [c for c in table.grain_columns if c in names]
    return [
        *table.temporal_partition_keys,
        *(c for c in grain if c not in table.temporal_partition_keys),
    ]


MAX_KEY_TRIES = 5


def _unique(
    table: TableKnowledge, key: list[str], query: Callable[[str], QueryResult]
) -> bool | None:
    return _unique_with(table, key, [], query)[0]


def _unique_with(
    table: TableKnowledge,
    key: list[str],
    also: Sequence[str],
    query: Callable[[str], QueryResult],
) -> tuple[bool | None, list[str], list[str]]:
    """Whether `key` is unique within the newest partition (None: no verdict, no row to
    count or the query refused as written), and which of the single columns `also` are,
    and which are counted not to be (a value repeated or missing), in the same read."""
    from core.knowledge.ontop_rows import _key_value

    where = all_of(newest_partition(table))
    # IRI keys have their own explicit normalization; joins compare raw values.
    # Preserve the conservative single-column NULL check and compare composite IRI
    # parts as a tuple so separators inside a value cannot create collisions.
    parts = [_key_value(exp.column(name, quoted=True)) for name in key]
    key_expression = (
        exp.cast(exp.column(key[0], quoted=True), "VARCHAR")
        if len(key) == 1
        else exp.Tuple(expressions=parts)
    )
    each = [exp.cast(exp.column(c, quoted=True), "VARCHAR").sql(dialect="trino") for c in also]
    counting = exp.select(
        "count(*)",
        f"count(DISTINCT {key_expression.sql(dialect='trino')})",
        *(f"count(DISTINCT {e})" for e in each),
    ).from_(table_ref(table.database, table.name))
    sql = render(counting.where(where) if where is not None else counting)
    try:
        rows, distinct, *others = (int(v or 0) for v in query(sql).rows[0])
    except QueryFailed as error:
        if error.transient:
            raise  # not counted: no verdict
        return None, [], []
    if rows == 0:
        return None, [], []
    counted = list(zip(also, others, strict=True))
    unique = [c for c, n in counted if n == rows]
    return rows == distinct, unique, [c for c, n in counted if n < rows]


# Columns besides the key a key's read counts the distinct values of, at most.
MAX_COUNTED_IDS = 6


def counted_ids(
    snapshot: KnowledgeSnapshot, published: KnowledgeSnapshot | None = None
) -> dict[str, list[str]]:
    """Each table's identifier columns, not its key, that a valid metric counts, its own or
    one `published` holds of the same table: counted unique in
    the key's read, a count of one is a count of the rows (counted.counts_rows), one
    figure with the key's. Only where a row is no day of an entity (no dated partition)."""
    found: dict[str, list[str]] = {}
    tables = {t.id: t for t in snapshot.tables}
    by_place = {(t.database, t.name): t.id for t in snapshot.tables}
    before = {
        t.id: by_place[(t.database, t.name)]
        for t in (published.tables if published else [])
        if (t.database, t.name) in by_place
    }
    metrics = [
        *snapshot.metrics,
        *(
            m.model_copy(update={"table": before[m.table]})
            for m in (published.metrics if published else [])
            if m.table in before
        ),
    ]
    for metric in metrics:
        table = tables.get(metric.table)
        column = metric.target_column
        if (
            table is None
            or table.temporal_partition_keys
            or table.latest_partition
            or metric.status != "valid"
            or metric.aggregation not in ("count", "count_distinct")
            or column is None
            or column in row_key(table)
        ):
            continue
        roles = {c.name: c.role for c in table.columns}
        held = found.setdefault(table.id, [])
        if roles.get(column) == "identifier" and column not in held:
            held.append(column)
    return {t: sorted(c)[:MAX_COUNTED_IDS] for t, c in found.items() if c}


def _verify_key(
    table: TableKnowledge, query: Callable[[str], QueryResult], also: Sequence[str] = ()
) -> TableKnowledge:
    """The stated grain, or the grain plus one more identifier when the grain repeats
    (a payment line id is unique only within its payment). `also`: single columns counted
    in the first read too, those unique kept as unique_sets (counted_ids)."""
    key = row_key(table)
    if not key or key == table.temporal_partition_keys:
        return table.model_copy(update={"key_columns": key, "key_verified": False})
    extra = [c.name for c in table.columns if c.role == "identifier" and c.name not in key]
    away = None
    unique: list[list[str]] = []
    repeating: list[list[str]] = []
    for at, candidate in enumerate([key, *([*key, c] for c in extra[: MAX_KEY_TRIES - 1])]):
        try:
            found, ids, not_ids = _unique_with(
                table, candidate, list(also) if at == 0 else [], query
            )
        except QueryFailed as error:
            away = error
            continue
        if at == 0:
            unique = [[c] for c in ids]
            repeating = [[c] for c in not_ids]
        if found:
            return table.model_copy(
                update={
                    "key_columns": candidate,
                    "key_verified": True,
                    "unique_sets": unique,
                    "counted_not_unique": repeating,
                }
            )
    return table.model_copy(
        update={
            "key_columns": key,
            "key_verified": False,
            "unique_sets": unique,
            "counted_not_unique": repeating,
            **_turned_away(table, "key", away),
        }
    )


def _excluded_rows(table: TableKnowledge, column: str, value: str, query) -> int | None:
    try:
        sql = _count(table, [condition(table, column, "=", value), *newest_partition(table)])
        return int(query(sql).rows[0][0] or 0)
    except QueryFailed as error:
        if error.transient:
            raise  # not counted: no verdict
        return None
    except LiteralError:
        return None


# An exclusion flag marks exceptions (test or excluded users). One that would leave out
# more than this share of the newest partition is a way of dividing rows, not a flag.
MAX_EXCLUDED_SHARE = 0.05


def _count_excluded(table: TableKnowledge, query: Callable[[str], QueryResult]) -> TableKnowledge:
    if all(c.excludes_rows_when is None for c in table.columns):
        return table
    reference = table.role in {"dimension", "dictionary"}
    columns = []
    for column in table.columns:
        value = column.excludes_rows_when
        if value is None:
            columns.append(column)
            continue
        # A reference table names things; its rows are not figures to leave out.
        try:
            rows = None if reference else _excluded_rows(table, column.name, value, query)
        except QueryFailed as error:
            # Not counted: a proposal, as one too wide is, unless the previous version
            # applied it (carry_unverified).
            table = table.model_copy(update=_turned_away(table, f"exclusion:{column.name}", error))
            rows = None
        share = rows / table.rows if rows is not None and table.rows else None
        if reference or rows is None or (share is not None and share > MAX_EXCLUDED_SHARE):
            column = column.model_copy(
                update={
                    "excludes_rows_when": None,
                    "excluded_rows": rows,
                    "proposed_exclusion": value,
                }
            )
        else:
            column = column.model_copy(update={"excluded_rows": rows})
        columns.append(column)
    return table.model_copy(update={"columns": columns})


def verify_exclusions(
    snapshot: KnowledgeSnapshot, query: Callable[[str], QueryResult]
) -> KnowledgeSnapshot:
    """Count what each proposed exclusion leaves out of the newest partition, and apply
    only those that look like flags for exceptions; the rest become proposals."""
    with ThreadPoolExecutor(max_workers=6) as pool:
        tables = list(pool.map(lambda t: _count_excluded(t, query), snapshot.tables))
    return snapshot.model_copy(update={"tables": tables})


def _count_struct_keys(
    table: TableKnowledge, query: Callable[[str], QueryResult]
) -> TableKnowledge:
    """A key struct the importer flattened into columns beside its own row key
    (link_struct_keys.struct_keys: a document's `_id` written id_model, id_code, ...),
    counted over every row the table's key is (its newest partition, the whole table
    when it has none): unique, it is one of the table's unique_sets, its composite
    business key. Not counted (the engine turning it away): said so, as a key is."""
    found = [list(u) for u in table.unique_sets]
    for leaves in struct_keys([(c.name, c.type) for c in table.columns]):
        if leaves in found:
            continue
        try:
            unique = _unique(table, [*table.temporal_partition_keys, *leaves], query)
        except QueryFailed as error:
            table = table.model_copy(update=_turned_away(table, "unique_sets", error))
            continue
        if unique:
            found.append(leaves)
    return table.model_copy(update={"unique_sets": found})


# Columns a business key is looked for among, at most, in the table's order.
MAX_KEY_CANDIDATES = 12


def _may_be_key(column: ColumnKnowledge, rows: int | None) -> bool:
    """A column that can hold one value a row, as measured: of a type keys are written in
    (text or integers: link_columns' key types; never a number of fractions, a time, a
    flag, a nested value), and not one whose profile listed fewer values than the table
    has rows (a code, a state). Its name says nothing: one table's key is `koid`, another's
    `lmslicenseid`, a third's a word of no key at all."""
    if column.name in SYSTEM or not column.type.lower().startswith(_KEY_TYPES):
        return False
    return not (column.values and rows is not None and len(column.values) < rows)


def _business_key(
    table: TableKnowledge,
    query: Callable[[str], QueryResult],
) -> TableKnowledge:
    """A table of the importer's (its row key `_record_id`, no dated partition: a record,
    or an array's elements) keyed by what is counted, never by the grain the analysis
    stated: that is the model's reading, and two analyses read one table's grain as
    `_record_id` once and its `id` the next (keys flipped between runs, and a concept
    bound to the importer's key lost its service twins). Its columns that may be keys
    (_may_be_key, in the table's order, at most MAX_KEY_CANDIDATES) and its row key are
    counted in one read over every row; with its key structs (_count_struct_keys), the
    key is one column before several, the first of the table's columns counted unique
    (a document's own fields come in its order, `_id` first), never by its name.
    `_record_id` is the key only where no business key is unique, whatever was stated (an
    array's elements are never keyed by a field of theirs), and, unverified, where
    nothing was counted unique (an empty table); every unique set counted stays in
    unique_sets."""
    names = {c.name for c in table.columns}
    if ROW_ID not in names or table.temporal_partition_keys or table.latest_partition:
        return table
    # A key struct's leaves are counted as one (_count_struct_keys), not each alone.
    leaves = {n for found in struct_keys([(c.name, c.type) for c in table.columns]) for n in found}
    # An array's elements are their parent's parts: a field unique among them today (a
    # hash once in a list) is no key of theirs (_without_parent_keys); only the row key is.
    candidates = [
        c.name
        for c in table.columns
        if PARENT_ID not in names and c.name not in leaves and _may_be_key(c, table.rows)
    ][:MAX_KEY_CANDIDATES]
    try:
        own, singles, not_singles = _unique_with(table, [ROW_ID], candidates, query)
    except QueryFailed as error:
        return table.model_copy(update=_turned_away(table, "key", error))
    table = _counted_not_unique(table, [[c] for c in not_singles])
    sets = [[c] for c in singles] + [
        list(u) for u in table.unique_sets if len(u) > 1 and not set(u) & SYSTEM
    ]
    if sets:
        order = {c.name: i for i, c in enumerate(table.columns)}
        chosen = min(sets, key=lambda s: (len(s), [order.get(c, len(order)) for c in s], s))
    elif own:
        chosen = [ROW_ID]
    elif not table.key_verified:
        # Nothing counted unique (an empty table holds no row to count): its stated
        # grain is no more evidence than another reading, so the row key is said, unverified.
        return table.model_copy(
            update={"key_columns": [ROW_ID], "grain_columns": [ROW_ID], "key_verified": False}
        )
    else:
        return table
    held = [list(u) for u in table.unique_sets]
    if table.key_verified and table.key_columns:
        held.append(list(table.key_columns))
    unique: list[list[str]] = []
    for found in [*held, *sets, *([[ROW_ID]] if own else [])]:
        # A stated key holding the row key (or an array's position) says no more than it.
        if found != chosen and found not in unique and not (len(found) > 1 and set(found) & SYSTEM):
            unique.append(found)
    return table.model_copy(
        update={
            "key_columns": chosen,
            "grain_columns": chosen,
            "key_verified": True,
            "unique_sets": unique,
        }
    )


_ELEMENT_PLACE = frozenset({PARENT_ID, POSITION})


def _without_parent_keys(table: TableKnowledge) -> TableKnowledge:
    """An array's elements (a table holding the importer's `_parent_id`) are never their
    parent's rows: a set of columns holding its parent key or its position is no key of
    its own, however unique it is counted today (one tag a device now, two tomorrow).
    Kept as one, the element table and its parent named one row each other both ways,
    and every row rule was inherited both ways (79 arrays keyed so made 164 joins key to
    key instead of 112). Its key is its row key."""
    if PARENT_ID not in {c.name for c in table.columns}:
        return table
    unique = [u for u in table.unique_sets if not set(u) & _ELEMENT_PLACE]
    update: dict[str, object] = {"unique_sets": unique}
    if set(table.key_columns) & _ELEMENT_PLACE:
        update |= {"key_columns": [ROW_ID], "grain_columns": [ROW_ID], "key_verified": False}
    return table.model_copy(update=update)


def verify_keys(
    snapshot: KnowledgeSnapshot,
    query: Callable[[str], QueryResult],
    published: KnowledgeSnapshot | None = None,
) -> KnowledgeSnapshot:
    """Each table's key counted (_verify_key), the identifiers its metrics, or
    `published`'s of it, count beside the key (counted_ids), the key structs an
    importer flattened (_count_struct_keys), and an importer's record table keyed by
    the business key counted unique (_business_key)."""
    counted = counted_ids(snapshot, published)

    def verified(table: TableKnowledge) -> TableKnowledge:
        keyed = _verify_key(table, query, counted.get(table.id, []))
        return _without_parent_keys(_business_key(_count_struct_keys(keyed, query), query))

    with ThreadPoolExecutor(max_workers=6) as pool:
        tables = list(pool.map(verified, snapshot.tables))
    return snapshot.model_copy(update={"tables": tables})


def _computes_alike(
    snapshot: KnowledgeSnapshot,
    metric: MetricKnowledge,
    fresh: KnowledgeSnapshot,
    verified: MetricKnowledge,
) -> bool:
    """Whether `metric` reads as the SQL the analysis verified `verified` as, so that its
    verdict is `verified`'s. Everything the verdict reads is in that SQL: the metric's
    filters, its denominator, the table's row rules (excluded and inherited) and its
    newest partition (metric_query), so a rule edited or a partition moved writes other
    SQL and is planned again. What the verdict reads besides the plan, the rows holding
    a filter value the profile did not see, asks of those same filter values over the
    same newest partition, from the same run's profiles: unchanged when only the words
    (label, synonyms, description) are. A person's scope is no input: it is applied to
    questions, not to the knowledge verified."""
    try:
        return metric_sql(snapshot, metric) == metric_sql(fresh, verified)
    except Exception:  # one it cannot write is verified again, to say why
        return False


def verify_changed(
    snapshot: KnowledgeSnapshot,
    fresh: KnowledgeSnapshot,
    query: Callable[[str], QueryResult],
    holds_time: Callable[[str, str], bool] | None = None,
) -> KnowledgeSnapshot:
    """Check again, after the merge and the replayed edits, each metric of the analysed
    tables that is not the one the analysis verified: a published metric kept over a
    new analysis, or one a person's edit redefined. Against the tables as they are now
    (a column gone is known without asking), then planned like any metric.

    `holds_time(table, column)`: whether a column holds time, on this analysis's profile.
    A metric's time-column verdict is its interpretation's, on the profile of the run
    that made it: kept, it is given again on this one (else a first analysis whose
    profiles were refused says its time columns hold none, and the next analysis, which
    reads them, keeps those verdicts). So is its verdict that the newest partition
    holds no row of a filter value (unseen.absent_problem): counted again on the newest
    partition now."""
    found = {m.id: m for m in fresh.metrics}
    analysed = {t.id for t in fresh.tables}
    # Each metric's SQL reads its table's rules: worked out once for each side.
    ruled, fresh_ruled = with_row_rules(snapshot), with_row_rules(fresh)

    held = {m.id for m in snapshot.metrics}

    def check(metric: MetricKnowledge) -> MetricKnowledge:
        if metric.divide_by is not None and metric.divide_by not in held:
            # Whichever analysis verified it, its denominator is not in this knowledge
            # (merged away): a figure of its numerator alone is no figure.
            error = DenominatorMissing(metric.id, metric.divide_by)
            return metric.model_copy(
                update={"status": "invalid", "problems": [f"[{error.code}] {error}"]}
            )
        if (only := rule_only(snapshot, metric)) is not None:
            # Whichever analysis verified it: 0 by construction is no figure.
            return metric.model_copy(
                update={"status": "invalid", "problems": [f"[{only.code}] {only}"]}
            )
        if metric.table not in analysed or (
            found.get(metric.id) == metric and not _needs_verdict(metric)
        ):
            return metric
        try:
            check_metric(metric, snapshot.table(metric.table))
            check_denominator(snapshot, metric)
        except EditError as error:
            return metric.model_copy(update={"status": "invalid", "problems": [str(error)]})
        if holds_time is not None:
            metric = _time_column_again(metric, holds_time)
        verified = found.get(metric.id)
        if (
            verified is not None
            and not _needs_verdict(verified)
            and _computes_alike(ruled, metric, fresh_ruled, verified)
        ):
            # Its words changed (a label, synonyms, a description), not what it computes:
            # the analysis planned this SQL already, and its verdict stands.
            return metric.model_copy(
                update={
                    "status": verified.status,
                    "problems": verified.problems,
                    "unverified": verified.unverified,
                }
            )
        return _verify(ruled, metric, query)

    with ThreadPoolExecutor(max_workers=6) as pool:
        metrics = list(pool.map(check, snapshot.metrics))
    return snapshot.model_copy(update={"metrics": metrics})


# The problem of a metric whose definition at publish is not the one verified.
CHANGED_AFTER_VERIFICATION = "검증한 뒤 정의가 바뀜: 게시된 정의는 검증되지 않음"


def _computation(metric: MetricKnowledge) -> tuple:
    """What a metric computes, as its SQL reads it: its table, aggregation, column,
    filters, time column and denominator."""
    return (
        metric.table,
        metric.aggregation,
        metric.target_column,
        [f.model_dump(mode="json") for f in metric.filters],
        metric.time_column,
        metric.divide_by,
    )


def held_as_verified(
    snapshot: KnowledgeSnapshot, verified: KnowledgeSnapshot
) -> tuple[KnowledgeSnapshot, list[str]]:
    """The invariant at publish: a valid metric is published as it was verified. `verified`
    is the knowledge as its last check left it (verify_changed, carry_unverified); a valid
    metric of `snapshot` whose definition is not its metric's there, or that is not there,
    was changed after the check, by no step that verifies: it is published invalid, saying
    so, never valid on another definition's verdict. The ids of those, beside."""
    checked = {m.id: _computation(m) for m in verified.metrics}
    changed: list[str] = []

    def held(metric: MetricKnowledge) -> MetricKnowledge:
        if metric.status != "valid" or checked.get(metric.id) == _computation(metric):
            return metric
        changed.append(metric.id)
        return metric.model_copy(
            update={"status": "invalid", "problems": [*metric.problems, CHANGED_AFTER_VERIFICATION]}
        )

    metrics = [held(m) for m in snapshot.metrics]
    return snapshot.model_copy(update={"metrics": metrics}), changed


def _time_column_again(
    metric: MetricKnowledge, holds_time: Callable[[str, str], bool]
) -> MetricKnowledge:
    """A metric's time-column verdict given on this analysis's profile, not carried."""
    problems = [p for p in metric.problems if not p.startswith(TIME_COLUMN_PROBLEM)]
    if metric.time_column and not holds_time(metric.table, metric.time_column):
        problems.append(f"{TIME_COLUMN_PROBLEM}{metric.time_column}")
    return metric.model_copy(update={"problems": problems})


def verify_metrics(
    snapshot: KnowledgeSnapshot, query: Callable[[str], QueryResult]
) -> KnowledgeSnapshot:
    # Each metric's SQL reads its table's rules: worked out once, not per metric. Only the
    # metrics are returned on `snapshot`, so the rules are not carried past the checks.
    ruled = with_row_rules(snapshot)
    with ThreadPoolExecutor(max_workers=6) as pool:
        metrics = list(pool.map(lambda m: _verify(ruled, m, query), snapshot.metrics))
    return snapshot.model_copy(update={"metrics": metrics})


def verify_identities(
    snapshot: KnowledgeSnapshot, query: Callable[[str], QueryResult]
) -> KnowledgeSnapshot:
    """Count each concept claim that is not a table's key, within the newest partition."""
    tables = {t.id: t for t in snapshot.tables}
    candidates = uniqueness_candidates(snapshot)

    def unique(candidate: tuple[str, list[str]]) -> bool | QueryFailed | None:
        table = tables[candidate[0]]
        try:
            return _unique(table, [*table.temporal_partition_keys, *candidate[1]], query)
        except QueryFailed as error:
            return error

    with ThreadPoolExecutor(max_workers=6) as pool:
        found = list(pool.map(unique, candidates))
    unique_sets: dict[str, list[list[str]]] = {}
    # A claim counted and found to repeat (or miss) a value: measured, it is no identity,
    # and what the version before counted of it is not held over it (merge).
    repeating: dict[str, list[list[str]]] = {}
    away: dict[str, QueryFailed] = {}
    for (table_id, columns), is_unique in zip(candidates, found, strict=True):
        if isinstance(is_unique, QueryFailed):
            away[table_id] = is_unique
        elif is_unique:
            unique_sets.setdefault(table_id, []).append(columns)
        elif is_unique is False:
            repeating.setdefault(table_id, []).append(columns)
    return snapshot.model_copy(
        update={
            "tables": [
                _without_parent_keys(
                    _counted_not_unique(t, repeating.get(t.id, [])).model_copy(
                        update={
                            # The columns the key's read counted unique (counted_ids) stay.
                            "unique_sets": [
                                *(u for u in t.unique_sets if u not in unique_sets.get(t.id, [])),
                                *unique_sets.get(t.id, []),
                            ],
                            **_turned_away(t, "unique_sets", away.get(t.id)),
                        }
                    )
                )
                for t in snapshot.tables
            ]
        }
    )


def carry_unverified(
    snapshot: KnowledgeSnapshot, previous: KnowledgeSnapshot | None
) -> KnowledgeSnapshot:
    """What this analysis could not count (unverified) holds what `previous` found for it:
    a metric the verdict of the same SQL (as verify_changed reads alike); a table its key,
    its unique sets and its date lags, over columns it still has; an exclusion the value
    it applied; a join the previous version held, over columns both its tables still have.
    With none to hold (a new metric, a first analysis, the SQL changed) the
    metric stays invalid saying why, the key unverified, the exclusion a proposal. What
    was held still says `unverified`, and the next analysis counts it again."""
    if previous is None:
        return snapshot
    # A held metric's SQL is written on both sides: each side's rules worked out once.
    ruled, previous_ruled = with_row_rules(snapshot), with_row_rules(previous)
    metrics_before = {m.id: m for m in previous.metrics}
    tables_before = {t.id: t for t in previous.tables}

    def metric(m: MetricKnowledge) -> MetricKnowledge:
        before = metrics_before.get(m.id)
        if m.unverified is None or before is None:
            return m
        if not _computes_alike(ruled, m, previous_ruled, before):
            return m
        return m.model_copy(update={"status": before.status, "problems": before.problems})

    def table(t: TableKnowledge) -> TableKnowledge:
        before = tables_before.get(t.id)
        if not t.unverified or before is None:
            return t
        names = {c.name for c in t.columns}
        update: dict[str, object] = {}
        if "key" in t.unverified and set(before.key_columns) <= names:
            update["key_columns"] = before.key_columns
            update["key_verified"] = before.key_verified
        if "unique_sets" in t.unverified:
            update["unique_sets"] = [u for u in before.unique_sets if set(u) <= names]
        if "partition_lag" in t.unverified:
            update["partition_lag"] = {
                c: lag for c, lag in before.partition_lag.items() if c in names
            }
        columns_before = {c.name: c for c in before.columns}
        columns = []
        for c in t.columns:
            was = columns_before.get(c.name)
            if (
                f"exclusion:{c.name}" in t.unverified
                and was is not None
                and c.proposed_exclusion is not None
                and was.excludes_rows_when == c.proposed_exclusion
            ):
                c = c.model_copy(
                    update={
                        "excludes_rows_when": c.proposed_exclusion,
                        "excluded_rows": was.excluded_rows,
                        "proposed_exclusion": None,
                    }
                )
            columns.append(c)
        return t.model_copy(update={**update, "columns": columns})

    # A join turned away: the previous version's, over columns both tables still have.
    columns = {t.id: {c.name for c in t.columns} for t in snapshot.tables}
    joins_before = {j.id: j for j in previous.joins}
    have = {j.id for j in snapshot.joins}
    held = [
        before
        for t in snapshot.tables
        for part in t.unverified
        if part.startswith("join:")
        and (before := joins_before.get(part.removeprefix("join:"))) is not None
        and before.id not in have
        and {c for c, _ in before.pairs} <= columns.get(before.child_table, set())
        and {p for _, p in before.pairs} | {c for c, _ in before.parent_conditions}
        <= columns.get(before.parent_table, set())
    ]
    return snapshot.model_copy(
        update={
            "metrics": [metric(m) for m in snapshot.metrics],
            "tables": [table(t) for t in snapshot.tables],
            "joins": [*snapshot.joins, *held],
        }
    )


def unverified_counts(snapshot: KnowledgeSnapshot, table_ids: set[str]) -> dict[str, int]:
    """How much of the tables `table_ids` the engine turned away, by kind, for a run's
    summary: none counted, none said."""
    counts = {
        "metrics": sum(m.unverified is not None for m in snapshot.metrics if m.table in table_ids)
    }
    for t in snapshot.tables:
        if t.id not in table_ids:
            continue
        for part in t.unverified:
            kind = {"exclusion": "exclusions", "join": "joins"}.get(part.split(":")[0], part)
            counts[kind] = counts.get(kind, 0) + 1
    return {kind: n for kind, n in counts.items() if n}


class EditVerdict(BaseModel):
    """What verifying a person's edit found: the knowledge with each metric it added or
    redefined verified, and those that are not (verify_edited)."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    snapshot: KnowledgeSnapshot
    # Metric id -> its problems: what it computes is wrong (no edit applies).
    invalid: dict[str, list[str]] = {}
    # Metric id -> why it has no verdict: the engine turned it away for now (try again).
    unverified: dict[str, str] = {}
    # Metric ids whose verification did not end within the budget (try again).
    unfinished: list[str] = []

    @property
    def verified(self) -> bool:
        return not (self.invalid or self.unverified or self.unfinished)


def edited_metrics(before: KnowledgeSnapshot, after: KnowledgeSnapshot) -> list[MetricKnowledge]:
    """The metrics `after` holds that `before` does not, or computes otherwise: what a
    person's edit gave the engine to run that no verification has seen."""
    from core.knowledge.edit import computation

    was = {m.id: computation(m) for m in before.metrics}
    return [m for m in after.metrics if was.get(m.id) != computation(m)]


def verify_edited(
    before: KnowledgeSnapshot,
    after: KnowledgeSnapshot,
    query_for: Callable[[MetricKnowledge], Callable[[str], QueryResult]],
    *,
    budget_s: float,
    workers: int = 6,
) -> EditVerdict:
    """Each metric a person's edit added or redefined, held to the bar an analysis's are
    (the same checks: a value its conditions name that the column is not seen to hold,
    unseen.unseen_values, counted again; its SQL planned, _verify), at most `workers` at
    once and within `budget_s` for them all; one not done by then is unfinished, not
    waited for. `query_for(metric)`: where its SQL runs."""
    ruled = with_row_rules(after)
    edited = edited_metrics(before, after)

    def one(metric: MetricKnowledge) -> MetricKnowledge:
        table = ruled.table(metric.table)
        listed = {c.name: set(c.values) for c in table.columns if c.values}
        seeded = metric.model_copy(
            update={"problems": unseen_values(metric.filters, listed.get), "unverified": None}
        )
        return _verify(ruled, seeded, query_for(metric))

    pool = ThreadPoolExecutor(max_workers=workers)
    futures = {pool.submit(one, m): m for m in edited}
    done, _ = wait(futures, timeout=budget_s)
    pool.shutdown(wait=False, cancel_futures=True)
    verified = {futures[f].id: f.result() for f in done}
    unfinished = sorted(m.id for f, m in futures.items() if f not in done)
    invalid = {
        i: m.problems for i, m in verified.items() if m.status == "invalid" and not m.unverified
    }
    unverified = {i: m.unverified for i, m in verified.items() if m.unverified}
    metrics = [verified.get(m.id, m) for m in after.metrics]
    return EditVerdict(
        snapshot=after.model_copy(update={"metrics": metrics}),
        invalid=invalid,
        unverified=unverified,
        unfinished=unfinished,
    )


# A join published before at least this share of its child rows found is held when a
# re-analysis would leave it unconfirmed. Inner-safe or not: a share this high not
# inner-safe was read on a bounded part of its child (link.discover sets it so). Held for
# what it found then, it says what is found now (_measured_again).
HELD_JOIN_COVERAGE = 0.99
# One left unconfirmed for what its name does not say, or not of which of several parents, is
# held by its values as they are now: by this share of the rows naming a key, as measured
# again. Of all its rows, one in a hundred naming none (a trip not ended yet) would lose it.
HELD_JOIN_FOUND = 0.9
UNNAMED = frozenset({LOW_CARDINALITY_PARENT, SHORT_NAME, CODES_ALONE, PARENTS_ALIKE})


def _measured_again(
    join: JoinKnowledge, rel: Relationship, snapshot: KnowledgeSnapshot
) -> JoinKnowledge:
    """A held join saying of itself what this analysis measured, as one it confirms does
    (assemble.measured_join): rows that found their parent when it was published may find
    none now, and a query or a foreign key told to Ontop goes by its coverage. Whether its
    days pair is asked again too (joins_by_day), paired by them when published or not: it is
    paired by those there are now, or is not. Not answered, it stays as published."""
    now = measured_join(rel, snapshot.project_id, snapshot.table(join.child_table).source_id)
    proof, before, by_day = now.verification, join.verification, now
    if join.aligned_on and not rel.days_read:
        by_day, days = join, before.aligned_days if before else []
        if proof is not None:
            proof = proof.model_copy(update={"aligned_days": days}) if days else before
    return join.model_copy(
        update={
            "cardinality": now.cardinality,
            "inner_safe": now.inner_safe,
            "coverage": now.coverage,
            "parent_unique": now.parent_unique,
            "parent_repeats": now.parent_repeats,
            "verification": proof,
            "aligned_on": by_day.aligned_on,
            "aligned_coverage": by_day.aligned_coverage,
        }
    )


def _named(snapshot: KnowledgeSnapshot, source_id: str | None) -> dict[str, str]:
    """Each table of a source by the name the source gives it (database.table), as the link
    stage names tables: the knowledge names them by the ids registered for them."""
    return {
        f"{t.database}.{t.name}": t.id
        for t in snapshot.tables
        if source_id is None or t.source_id == source_id
    }


def joins_by_day(
    snapshot: KnowledgeSnapshot, source_id: str
) -> frozenset[tuple[str, str, tuple[tuple[str, str], ...]]]:
    """The version's joins the link stage asks the days of again (link.discover), by the
    source's names for its tables: those that may be held (hold_published_joins), paired by
    the day or not. Published of one day, two daily tables pair none yet."""
    names = {id_: name for name, id_ in _named(snapshot, source_id).items()}
    return frozenset(
        (names[j.child_table], names[j.parent_table], tuple(j.pairs))
        for j in snapshot.joins
        if len(j.pairs) == 1
        and not j.parent_conditions
        and j.child_table in names
        and j.parent_table in names
    )


def hold_published_joins(
    snapshot: KnowledgeSnapshot,
    previous: KnowledgeSnapshot | None,
    relationships: Sequence[Relationship],
    source_id: str | None = None,
) -> tuple[KnowledgeSnapshot, dict[str, list[str]]]:
    """A join `previous` published, single-column, that this analysis leaves unconfirmed (one
    of its pairs, said why) stays published: a rule of the link stage changing is no reason to
    lose it. It covered HELD_JOIN_COVERAGE of its child rows, or is unconfirmed for want of a
    name (UNNAMED) and found again as `relationships` measured it (HELD_JOIN_FOUND). What it
    says of itself is what they measured (_measured_again), and as published where they did
    not. Its unconfirmed pair stays beside it, its reason saying what the stage now thinks,
    for a person to approve dropping it. Returned with the joins held, by reason (join ids).
    `relationships` are of the source `source_id`, its tables by the source's names."""
    if previous is None:
        return snapshot, {}
    have = {(j.child_table, j.parent_table, tuple(j.pairs)) for j in snapshot.joins}
    tables = {t.id: {c.name for c in t.columns} for t in snapshot.tables}
    unconfirmed = {
        (p.table, p.other_table, ((p.column, p.other_column),)): p.reason
        for p in snapshot.unconfirmed_pairs
    }
    ids = _named(snapshot, source_id)
    measured = {
        (
            ids.get(r.child_table, r.child_table),
            ids.get(r.parent_table, r.parent_table),
            tuple((p.child, p.parent) for p in r.pairs),
        ): r
        for r in relationships
        if r.measurement is not None and not r.parent_conditions
    }

    def found(rel: Relationship | None) -> float:
        return rel.measurement.named_containment if rel and rel.measurement else 0.0

    held: dict[str, list[str]] = {}
    joins = list(snapshot.joins)
    for join in previous.joins:
        signature = (join.child_table, join.parent_table, tuple(join.pairs))
        reason, rel = unconfirmed.get(signature), measured.get(signature)
        if (
            reason is None
            or signature in have
            or len(join.pairs) != 1
            or join.parent_conditions
            or not (
                (join.coverage or 0.0) >= HELD_JOIN_COVERAGE
                or (reason in UNNAMED and found(rel) >= HELD_JOIN_FOUND)
            )
        ):
            continue
        [(child, parent)] = join.pairs
        if child not in tables.get(join.child_table, set()) or parent not in tables.get(
            join.parent_table, set()
        ):
            continue
        joins.append(_measured_again(join, rel, snapshot) if rel else join)
        held.setdefault(reason, []).append(join.id)
    return snapshot.model_copy(update={"joins": joins}), held
