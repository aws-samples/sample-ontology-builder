"""Discover join relationships from the values themselves, then measure them.

Names follow conventions only some warehouses keep (`country_iso2_cd` joins
`first_login_country_cd`), so relationships come from value containment:

1. candidate columns hold key-like values: text or integers, short, not prose,
   not dates, more than one value; or days written as a number (a calendar's key),
   compared only with one their name points at;
2. a value that names nothing (profile.names_nothing: no letter or digit, short), one
   out of the column's shape (profile.dominant_shape: a word among numbers), or a
   column's own "no value" marker as known, is not compared unless the source or a
   reviewer explicitly defines it as a code;
   values held by many columns (`0`, `1`, `Y`) are dropped from comparison, but for
   the codes a table keys its rows by (a port's, a yard's: link_suggestions);
3. every relationship needs a parent: a side whose values are unique in its
   table. The child's values must be contained in the parent's;
4. small domains are compared exactly. Large domains are compared through a
   hash sketch read over the whole partition: the values whose hash falls below
   a threshold. The threshold is the same in every table, so one domain yields
   the same subset wherever it appears (row samples of different tables would
   not overlap). A small domain beside a far larger key keeps too few values at the
   key's level to tell: where its name points at the key, its own values are looked
   up in the key's column exactly;
5. a composite key is formed only when the single best column is not unique on
   the parent side, and only from columns of the same parent table; or from a key
   struct an importer flattened into columns, toward the tables holding its leaves
   (link_struct_keys); or, between tables of any size, from an identifier repeated in
   the parent and the number of the row within it, named alike (line_keys);
6. every relationship is measured: matched rows and fan-out in both directions.
   N:M results are shared value domains, not joins.
"""

import json
import logging
import threading
import time
from collections import defaultdict
from collections.abc import Callable, Collection, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime

from core.analysis.athena import QueryFailed, QueryResult, retrying
from core.analysis.link_axes import Axis, shared_axes
from core.analysis.link_columns import DefinedValues, Markers, candidate_columns
from core.analysis.link_dates import align
from core.analysis.link_declared import flattened_candidates, one_direction
from core.analysis.link_dictionaries import (
    dictionary_sql,
    dictionary_tables,
    fixed_values,
    group_of,
    is_reference,
    plain_keys_over_groups,
    scoped_candidates,
)
from core.analysis.link_keys import row_numbers
from core.analysis.link_relationships import (
    CHILD_MEASURE_ROWS,
    Measurement,
    Relationship,
    _fanout_parts,
    _without_redundant_composites,
    batch_fanout_sql,
    batch_measurements,
    best_per_child,
    composites,
    confirmed,
    fanout_sql,
    find_candidates,
    judge,
    line_keys,
    one_parent_per_column,
    two_own_keys,
    unconfirm_dense_keys,
    unconfirm_low_cardinality_parents,
    unconfirm_references_as_parents,
    unconfirm_role_references,
    witnesses,
)
from core.analysis.link_short_names import ShortNames
from core.analysis.link_sketches import (
    Lookups,
    drop_widespread,
    fill_sketches,
    look_up_named,
    look_up_roles,
    look_up_thin,
)
from core.analysis.link_struct_keys import counted_candidates, counted_keys, struct_candidates
from core.analysis.link_suggestions import settle, short_named, suggestions
from core.analysis.profile import TableProfile, dominant_shape
from core.query.join_contract import JoinVerification, comparison_supported, signature
from core.sources.json_files import PARENT_ID

log = logging.getLogger(__name__)

# How many children of one parent key are measured in one query: each reads as many
# as CHILD_MEASURE_ROWS of its rows, so a batch reads up to FANOUT_BATCH times that.
FANOUT_BATCH = 16
# Athena's longest query, in bytes: a batch longer is measured in halves.
QUERY_BYTES = 262_144


@dataclass
class LinkResult:
    relationships: list[Relationship]
    # Columns of different tables that read as one breakdown where their figures meet.
    shared_axes: list[Axis] = field(default_factory=list)
    widespread_values: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    # The columns of numbers two groups of a dictionary hold alike, given no domain
    # (DOMAIN_AMBIGUOUS, scoped_candidates).
    ambiguous_domains: list[str] = field(default_factory=list)
    # Every row of each small reference table read for code groups, keyed by table id;
    # columns follow that table's profile.
    dictionary_rows: dict[str, list[list[str | None]]] = field(default_factory=dict)
    # What the stage scanned, by the kind of query: sketch, lookup, dictionary, fanout,
    # align (the cost of each read, to be seen per analysis).
    scanned: dict[str, int] = field(default_factory=dict)


# A relationship by its tables' names and its pairs of columns.
Named = tuple[str, str, tuple[tuple[str, str], ...]]


def _said(rel: Relationship) -> Named:
    return (rel.child_table, rel.parent_table, tuple((p.child, p.parent) for p in rel.pairs))


def discover(
    profiles: list[TableProfile],
    filters: dict[str, str],
    query: Callable[[str], QueryResult],
    *,
    measure: bool = True,
    markers: Markers | None = None,
    defined_values: DefinedValues | None = None,
    provided: Sequence[Relationship] = (),
    directed: Sequence[Relationship] = (),
    by_day: Collection[Named] = (),
) -> LinkResult:
    """`markers`: known missing markers. `defined_values`: scoped source/reviewer code
    exceptions, used by candidates, dictionary groups and every fan-out measurement.
    `provided`: candidates beside the values' own, measured as any; `directed`, those of
    them that say which side is the parent (a column comment, a structural link), not
    peers a key note pairs: they decide a column's parent (one_parent_per_column).
    Arrays flattened into tables of their own (flattened_candidates) are both. A key
    struct flattened into columns of its own proposes the tables holding its leaves
    (struct_candidates): candidates beside the values', not directed.
    `by_day`: the published joins asked of their days as a join found here is, though a rule
    leaves them unconfirmed (verify.joins_by_day): they may stay published
    (verify.hold_published_joins). Not asked, one paired by the day answers no newer day, and
    one not paired goes on giving every day of the child its parent's newest."""
    flattened = flattened_candidates(profiles)
    # What the source's material says (comments, declared keys, its structure), marked so
    # on what is measured of it: never taken for a coincidence later (assemble.beside_keys).
    said = {
        (r.child_table, r.parent_table, tuple((p.child, p.parent) for p in r.pairs))
        for r in provided
    }
    provided = [*provided, *flattened, *struct_candidates(profiles)]
    directed = [*directed, *flattened]
    scanned: dict[str, int] = defaultdict(int)
    lock = threading.Lock()
    # Each stage's time, and what it worked on: what the stage costs as the tables grow.
    # Said as each stage ends, not only at the end: a link cut off by its invocation's
    # time says how far it came (else one says nothing for fifteen minutes).
    spent: dict[str, int] = defaultdict(int)
    last = time.monotonic()

    def lap(stage: str, **counts: int) -> None:
        nonlocal last
        now = time.monotonic()
        ms = int((now - last) * 1000)
        spent[stage] += ms
        last = now
        log.info("link.stage %s", json.dumps({"stage": stage, "ms": ms, **counts}, sort_keys=True))

    def reading(kind: str) -> Callable[[str], QueryResult]:
        def run_query(sql: str) -> QueryResult:
            result = query(sql)
            with lock:
                scanned[kind] += result.scanned_bytes
            return result

        return run_query

    columns = candidate_columns(profiles, markers, defined_values)
    shapes = {
        f"{p.database}.{p.table}.{c.name}": dominant_shape(c) for p in profiles for c in p.columns
    }
    errors = fill_sketches(columns, filters, reading("sketch")) if measure else []
    lap("sketch", columns=len(columns), errors=len(errors))
    widespread = drop_widespread(columns)
    looked_up: Lookups = {}
    if measure:
        looked_up, missed = look_up_thin(columns, filters, reading("lookup"))
        errors += missed
    lap("lookup", looked_up=len(looked_up))
    dictionary_rows: dict[str, list[list[str | None]]] = {}
    # Each table's profiled values: which code group of a dictionary is a child table's
    # own, where groups tie (scoped_candidates).
    held = {
        f"{p.database}.{p.table}": {v.value for c in p.columns for v in c.listed()}
        for p in profiles
    }
    ambiguous_domains: list[str] = []
    # Each table's columns of one value alone over all its linked rows (the sample read
    # whole, or measured): the group a child's codes are of, where its table names it
    # (scoped_candidates).
    scopes = {c.name.lower() for d in dictionary_tables(profiles) for c in d.columns}
    fixed = fixed_values(profiles, reading("fixed") if measure else None, filters, scopes, errors)
    keyed, partial = find_candidates(columns, looked_up)
    if measure:
        # A key named in a second role (origin beside dest): looked up from the candidates.
        roles, missed = look_up_roles(columns, keyed, looked_up, filters, reading("lookup"))
        errors += missed
        # Candidates again only where a role was found (a lookup finding none adds none).
        if any(shared for shared, _ in roles.values()):
            looked_up = {**looked_up, **roles}
            keyed, partial = find_candidates(columns, looked_up)
    lap("roles", looked_up=len(looked_up))
    reference = {f"{p.database}.{p.table}" for p in profiles if is_reference(p)}
    own = row_numbers(columns)
    # The tables of an array's elements, each holding its parent's key: where a source's
    # own position of an element is one (element_position).
    arrays = frozenset(
        f"{p.database}.{p.table}" for p in profiles if any(c.name == PARENT_ID for c in p.columns)
    )
    relationships = [
        *best_per_child(keyed, arrays),
        *composites(partial, keyed, reference, own=own),
        *line_keys(partial, keyed, columns, reference, own),
    ]
    lap("candidates", keyed=len(keyed), partial=len(partial), relationships=len(relationships))
    if measure:
        joined = {
            (f"{r.child_table}.{p.child}", r.parent_table) for r in relationships for p in r.pairs
        }
        relationships += composites(partial, keyed, reference, with_keys=True, own=own)
        for dictionary in dictionary_tables(profiles):
            try:
                table_id = f"{dictionary.database}.{dictionary.table}"
                rows = reading("dictionary")(
                    dictionary_sql(dictionary, filters.get(table_id, ""))
                ).rows
            except QueryFailed as error:
                errors.append(f"{dictionary.database}.{dictionary.table}: {error}")
                continue
            dictionary_rows[f"{dictionary.database}.{dictionary.table}"] = rows
            relationships += scoped_candidates(
                columns,
                dictionary,
                rows,
                joined,
                markers,
                ambiguous_domains,
                held,
                defined_values=defined_values,
                fixed=fixed,
            )
    lap("dictionary", dictionaries=len(dictionary_rows), relationships=len(relationships))
    # A table with no single-column key counted by a time and an entity column (an hourly
    # reading of a station): unique, its key proposes joins from tables holding both.
    if measure:
        counted, missed = counted_keys(profiles, filters, reading("key"))
        errors += missed
        provided = [*provided, *counted_candidates(profiles, counted)]
    # An importer can prove that a field refers to its parent record even when the
    # tables have just one key. It supplies candidates, never a pre-approved join.
    available = {f"{p.database}.{p.table}": {c.name for c in p.columns} for p in profiles}
    for supplied in provided:
        if any(
            pair.child not in available.get(supplied.child_table, set())
            or pair.parent not in available.get(supplied.parent_table, set())
            for pair in supplied.pairs
        ):
            raise ValueError("A supplied relationship names columns outside this analysis.")
        if not any(
            rel.child_table == supplied.child_table
            and rel.parent_table == supplied.parent_table
            and rel.pairs == supplied.pairs
            and rel.parent_conditions == supplied.parent_conditions
            for rel in relationships
        ):
            relationships.append(supplied.model_copy(deep=True))
    # What a short word or a list's codes suggest, where nothing above pairs the column with
    # that table: beside the rest, so that no composite, line or dictionary group is read
    # otherwise for it (link_suggestions).
    names = ShortNames.of(columns)
    paired = {
        (f"{r.child_table}.{p.child}", r.parent_table) for r in relationships for p in r.pairs
    }
    numbers = short_named(columns, paired, names)
    if measure:
        by_name, missed = look_up_named(numbers, filters, reading("lookup"))
        errors += missed
    else:
        by_name = {}
    hinted, left_out = suggestions(columns, paired, names, numbers, by_name)
    suggested = {(str(child), str(parent)) for child, parent, _ in hinted}
    relationships += best_per_child(hinted, arrays)
    lap("suggested", suggested=len(suggested), left_out=left_out)
    for rel in relationships:
        if (
            rel.child_table,
            rel.parent_table,
            tuple((p.child, p.parent) for p in rel.pairs),
        ) in said:
            rel.declared = True
    measured = len(relationships)
    regrouped: list[Relationship] = []
    again: list[Relationship] = []
    if measure:
        profiled = {f"{p.database}.{p.table}": p for p in profiles}

        def measure_one(rel: Relationship, values: list[int]) -> None:
            judge(
                rel,
                Measurement(
                    child_rows=values[0],
                    parent_rows=values[1],
                    child_matched_rows=values[2],
                    parent_matched_rows=values[3],
                    joined_rows=values[4],
                    max_parent_rows_per_child_key=values[5],
                    max_child_rows_per_parent_key=values[6],
                    child_null_key_rows=values[7],
                    max_rows_per_parent_key=values[8],
                    parent_duplicate_keys=values[9],
                ),
            )
            child_profile = profiled.get(rel.child_table)
            parent_profile = profiled.get(rel.parent_table)
            complete = (
                child_profile is not None
                and child_profile.partition_rows == values[0]
                and values[0] < CHILD_MEASURE_ROWS
            )
            rel.verification = JoinVerification(
                signature=signature(
                    [(p.child, p.parent) for p in rel.pairs],
                    [(c.column, c.value) for c in rel.parent_conditions],
                ),
                measured_at=datetime.now(UTC),
                child_scope=filters.get(rel.child_table, ""),
                parent_scope=filters.get(rel.parent_table, ""),
                child_sampled=not complete,
                all_child_rows_matched=(values[2] == values[0] if complete and values[0] else None),
                parent_partition=parent_profile.partition.values
                if parent_profile is not None and parent_profile.partition
                else {},
                child_types={
                    c.name: c.type
                    for c in child_profile.columns
                    if c.name in {p.child for p in rel.pairs}
                }
                if child_profile
                else {},
                parent_types={
                    c.name: c.type
                    for c in parent_profile.columns
                    if c.name
                    in {p.parent for p in rel.pairs} | {p.column for p in rel.parent_conditions}
                }
                if parent_profile
                else {},
            )
            if not complete:
                rel.inner_safe = False
                if rel.cardinality == "1:1":
                    rel.cardinality = "N:1"

        # Asked again after a wait while the source's engine turns it away (transient).
        ask = retrying(reading("fanout"))

        def run(rel: Relationship) -> None:
            sql = fanout_sql(
                rel,
                filters.get(rel.child_table, ""),
                filters.get(rel.parent_table, ""),
                markers,
                shapes,
                defined_values=defined_values,
            )
            try:
                values = [int(v or 0) for v in ask(sql).rows[0]]
            except QueryFailed as error:
                rel.status, rel.error = "failed", str(error)[:500]
                rel.turned_away = bool(error.transient)
                return
            measure_one(rel, values)

        def measure_all(rels: list[Relationship]) -> None:
            """Every relationship measured: those of one parent key together, up to
            FANOUT_BATCH in a query, the parent read once. A batch that fails:
            - transient (the source's quota or capacity): asked again as it was, after a
              wait (ask); still turned away, each of its relationships fails turned away
              with that refusal (no verdict), rather than sending the engine more queries;
            - too long for Athena (QUERY_BYTES), or failed for itself (a type, memory,
              the time it took): measured in halves, each half the same way;
            - one relationship alone: its own query, failing with its own error."""
            by_parent: dict[str, list[Relationship]] = defaultdict(list)
            for rel in rels:
                child_profile = profiled.get(rel.child_table)
                parent_profile = profiled.get(rel.parent_table)
                child_types = (
                    {c.name: c.type for c in child_profile.columns} if child_profile else {}
                )
                types = {c.name: c.type for c in parent_profile.columns} if parent_profile else {}
                if any(
                    not comparison_supported(child_types.get(p.child, ""), types.get(p.parent, ""))
                    for p in rel.pairs
                ):
                    rel.status = "failed"
                    rel.error = "키 타입 변환의 비교 규칙을 명시적으로 확인해야 합니다."
                    continue
                for condition in rel.parent_conditions:
                    condition.data_type = types.get(condition.column, "string")
                where = (filters.get(rel.child_table, ""), filters.get(rel.parent_table, ""))
                by_parent[
                    _fanout_parts(rel, *where, markers, shapes, defined_values=defined_values)[2]
                ].append(rel)
            batches = [
                group[start : start + FANOUT_BATCH]
                for group in by_parent.values()
                for start in range(0, len(group), FANOUT_BATCH)
            ]

            def halves(batch: list[Relationship]) -> None:
                half = len(batch) // 2
                measure_batch(batch[:half])
                measure_batch(batch[half:])

            def measure_batch(batch: list[Relationship]) -> None:
                if len(batch) == 1:
                    run(batch[0])
                    return
                sql = batch_fanout_sql(
                    batch, filters, markers, shapes, defined_values=defined_values
                )
                if len(sql.encode()) > QUERY_BYTES:
                    halves(batch)
                    return
                try:
                    rows = ask(sql).rows
                except QueryFailed as error:
                    if error.transient:
                        for rel in batch:
                            rel.status, rel.error = "failed", str(error)[:500]
                            rel.turned_away = True
                    else:
                        halves(batch)
                    return
                for rel, values in zip(batch, batch_measurements(rows, len(batch)), strict=True):
                    measure_one(rel, values)

            with ThreadPoolExecutor(max_workers=6) as pool:
                list(pool.map(measure_batch, batches))

        measure_all(relationships)
        relationships = settle(relationships, suggested, columns, names, own, provided)
        # A key into a dictionary that repeats across its groups: measured again within
        # the group it belongs to.
        for rel in relationships:
            m = rel.measurement
            if (
                rel.status == "shared_domain"
                and not rel.parent_conditions
                and rel.parent_table in dictionary_rows
                and m is not None
                and (m.parent_duplicate_keys or 0) > 0
            ):
                group = group_of(
                    rel,
                    profiled[rel.parent_table],
                    dictionary_rows[rel.parent_table],
                    columns,
                    markers,
                    defined_values=defined_values,
                    fixed=fixed,
                )
                if group is not None:
                    rel.parent_conditions = [group]
                    rel.why = ""
                    regrouped.append(rel)
        measure_all(regrouped)
        # A code column kept from a dictionary's groups by a composite that measured no
        # join (formed on a few sketched values) is looked for again among the groups the
        # dictionary is partitioned by: its own split into code groups.
        failed = {
            (f"{r.child_table}.{p.child}", r.parent_table)
            for r in relationships
            if len(r.pairs) > 1 and r.status != "join"
            for p in r.pairs
        }
        for dictionary in dictionary_tables(profiles):
            table_id = f"{dictionary.database}.{dictionary.table}"
            split = set(dictionary.partition.last) if dictionary.partition else set()
            if table_id not in dictionary_rows or not split:
                continue
            again += [
                r
                for r in scoped_candidates(
                    columns,
                    dictionary,
                    dictionary_rows[table_id],
                    joined - failed,
                    markers,
                    ambiguous_domains,
                    held,
                    defined_values=defined_values,
                    fixed=fixed,
                )
                if (f"{r.child_table}.{r.pairs[0].child}", table_id) in failed
                and {c.column for c in r.parent_conditions} <= split
            ]
        measure_all(again)
        relationships += again
        # A key declared on both sides, measured both ways: one direction kept.
        one_direction(relationships, provided)
        lap(
            "fanout",
            measured=len(relationships),
            regrouped=len(regrouped),
            again=len(again),
        )
        table_rows = {
            f"{p.database}.{p.table}": p.partition_rows for p in profiles if p.partition_rows
        }
        witnessed = witnesses(relationships)
        for rel in relationships:
            two_own_keys(rel, own, table_rows, witnessed)
        relationships = _without_redundant_composites(relationships)
        unconfirm_dense_keys(relationships, columns, own)
        unconfirm_role_references(relationships)
        unconfirm_references_as_parents(relationships, columns, own)
        unconfirm_low_cardinality_parents(relationships, columns, own, provided, names)
        one_parent_per_column(relationships, columns, own, directed, names)
        relationships = plain_keys_over_groups(relationships)
        by_id = {f"{p.database}.{p.table}": p for p in profiles}

        def check(rel: Relationship) -> None:
            align(rel, by_id, filters, reading("align"))

        # A join, or one published before that a rule leaves unconfirmed now.
        dated = [
            rel
            for rel in relationships
            if rel.status == "join"
            or (not confirmed(rel) and not rel.parent_conditions and _said(rel) in by_day)
        ]
        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(check, dated))
        lap("align", relationships=len(dated))
    line = {
        "tables": len(profiles),
        "columns": len(columns),
        "keyed": len(keyed),
        "partial": len(partial),
        "measured": measured,
        "suggested": len(suggested),
        "regrouped": len(regrouped),
        "again": len(again),
        "aligned": len(relationships) if measure else 0,
        "ms": dict(spent),
    }
    log.info("link.candidates %s", json.dumps(line, sort_keys=True))
    relationships.sort(key=lambda r: (r.status != "join", r.child_table, r.parent_table))
    return LinkResult(
        relationships=relationships,
        shared_axes=shared_axes(columns, relationships),
        widespread_values=widespread[:200],
        errors=errors,
        ambiguous_domains=sorted(set(ambiguous_domains)),
        dictionary_rows=dictionary_rows,
        scanned=dict(scanned),
    )
