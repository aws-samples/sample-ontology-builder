"""Combine a source's new knowledge with what the project already knows."""

import json
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from core.knowledge.computation import definition_key
from core.knowledge.concepts import parent_row_references
from core.knowledge.edit import no_value_basis
from core.knowledge.identifiers import binding_key, column_parts
from core.knowledge.model import (
    NO_SCOPE_PROPOSAL,
    ColumnKnowledge,
    Concept,
    DefinitionPair,
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricAnalysisObservation,
    MetricComputation,
    MetricKnowledge,
    TableKnowledge,
)
from core.knowledge.proposal_identity import fingerprint
from core.sources.json_files import SYSTEM
from core.sources.value_definitions import defined_code


class SourceConflict(ValueError):
    """Another source already holds a table of the same name; the message says which."""


# Rows of a table as counted again that still read as the same table: within this
# factor of the last count, either way (a device list a month on, not a copy refilled).
ROWS_ALIKE = 2.0


def _same_evidence(before: TableKnowledge, after: TableKnowledge) -> bool:
    """Whether what a role is read from is unchanged: the same columns of the same types,
    the same dated partitions, and rows comparable in number (ROWS_ALIKE)."""

    def columns(t: TableKnowledge) -> set[tuple[str, str]]:
        return {(c.name.lower(), c.type.lower()) for c in t.columns}

    if columns(before) != columns(after):
        return False
    if before.temporal_partition_keys != after.temporal_partition_keys:
        return False
    if before.rows is None or after.rows is None:
        return before.rows == after.rows
    small, large = sorted((before.rows, after.rows))
    return large <= ROWS_ALIKE * small if small else large == 0


def _held_identities(
    active: KnowledgeSnapshot, tables: list[TableKnowledge], concepts: dict[str, Concept]
) -> dict[str, Concept]:
    """A table's own record concept kept over a re-analysis of the unchanged table
    (_same_evidence): the concept active's knowledge has the table as the identity of,
    on the same columns, claimed again, and another concept's claim of exactly those
    columns there dropped. Which concept a table's rows are is the interpret model's
    reading, and two analyses of one unchanged table read it differently (a snapshot's
    own concept dropped made its unique id the identity of another concept, whose
    references then lost their target, and a service's role with them). A table that
    changed is read again; a person's concept edit is replayed after the merge."""
    published = {t.id: t for t in active.tables}
    unchanged = {
        t.id
        for t in tables
        if t.id in published
        and published[t.id].source_id == t.source_id
        and _same_evidence(published[t.id], t)
    }
    # What the re-analysis counted and found to repeat: no identity, whatever was held.
    repeating = {t.id: t.counted_not_unique for t in tables}
    owned: dict[tuple[str, tuple[str, ...]], str] = {}
    stated: list[tuple[str, str, str]] = []  # (concept, table, column) of a reference stated
    for concept in active.concepts:
        for binding in concept.bindings:
            if not binding.aligned or binding.table not in unchanged:
                continue
            if binding.identity:
                if list(binding.columns) in repeating.get(binding.table, []):
                    continue
                owned[(binding.table, tuple(binding.columns))] = concept.name
            elif binding.join is None and len(binding.columns) == 1:
                stated.append((concept.name, binding.table, binding.columns[0]))
    if not owned and not stated:
        return concepts
    keys = {t.id: [c for c in t.key_columns if c not in t.temporal_partition_keys] for t in tables}
    names = {t.id: {c.name for c in t.columns} for t in tables}
    held = dict(concepts)
    for (table, columns), name in sorted(owned.items()):
        claim = {f"{table}.{c}" for c in columns}
        # The importer's row number as the table's key, the identity another set: a claim
        # of that number names this table's rows (it is no other table's instance), so
        # another concept claiming it reads the rows as another concept, and would take
        # the identity by the key (an array of hashes whose hash was the identity read
        # next as an "entry" by its row number).
        row_key = (
            {f"{table}.{c}" for c in keys.get(table, [])}
            if keys.get(table) and set(keys[table]) <= SYSTEM and set(keys[table]) != set(columns)
            else set()
        )
        for other, concept in list(held.items()):
            if other == name:
                continue
            # Only another concept claiming exactly those columns there (another reading
            # of what the rows are): one claiming a part of them (a game a product of
            # (game_id, product_id) belongs to) is a reference, and stays.
            mine = {i for i in concept.identifiers if i.startswith(f"{table}.")}
            gone = (claim if mine == claim else set()) | (mine & row_key)
            if gone:
                kept = [i for i in concept.identifiers if i not in gone]
                held[other] = concept.model_copy(update={"identifiers": kept})
        own = held.get(name) or next(c for c in active.concepts if c.name == name)
        # Its own claim of the table's key, where the identity was another set counted
        # unique (a user table keyed by id whose identity is its userid, every log naming
        # users by it): the key would take the identity, and part the references from it.
        key = keys.get(table, [])
        extra = (
            {f"{table}.{c}" for c in key if c not in columns}
            if key and list(key) != list(columns)
            else set()
        )
        held[name] = own.model_copy(
            update={"identifiers": sorted({*own.identifiers, *claim} - extra)}
        )
    # A reference the active version states (a device's customerinformation_customerid of
    # a customer) the re-analysis no longer claims at all, its column still there: kept.
    # One the re-analysis claims for another concept is its reading, and stands.
    claimed = {i for concept in held.values() for i in concept.identifiers}
    for name, table, column in sorted(stated):
        where = f"{table}.{column}"
        if where in claimed or column not in names.get(table, set()):
            continue
        own = held.get(name) or next(c for c in active.concepts if c.name == name)
        held[name] = own.model_copy(update={"identifiers": sorted({*own.identifiers, where})})
        claimed.add(where)
    return held


def _held_unique_sets(
    active: KnowledgeSnapshot, tables: list[TableKnowledge]
) -> list[TableKnowledge]:
    """The set of columns an unchanged table's identity was counted unique on in the
    active version (a hash list's hash, its key the importer's row number), kept among
    its unique sets where the re-analysis did not count it: a table whose key another
    concept claimed is not counted again (concepts.uniqueness_candidates), and without
    the count the identity _held_identities keeps would be no identity at all. One the
    re-analysis counted and found to repeat (counted_not_unique: a hash list now holding
    a hash twice) is not held: the new count is the evidence, the unchanged columns and
    row count of _same_evidence say nothing of the values."""
    published = {t.id: t for t in active.tables}
    sets: dict[str, list[list[str]]] = defaultdict(list)
    for concept in active.concepts:
        for binding in concept.bindings:
            before = published.get(binding.table)
            if (
                binding.identity
                and binding.aligned
                and before is not None
                and binding.columns in before.unique_sets
            ):
                sets[binding.table].append(list(binding.columns))
    found = []
    for table in tables:
        before = published.get(table.id)
        carried = [
            s
            for s in sets.get(table.id, [])
            if s not in table.unique_sets
            and s != table.key_columns
            and s not in table.counted_not_unique
        ]
        if (
            carried
            and before is not None
            and before.source_id == table.source_id
            and _same_evidence(before, table)
        ):
            table = table.model_copy(update={"unique_sets": [*table.unique_sets, *carried]})
        found.append(table)
    return found


def _held_roles(active: KnowledgeSnapshot, tables: list[TableKnowledge]) -> list[TableKnowledge]:
    """A table's published role (and the time character read with it) and label kept over a
    re-analysis whose evidence of it is unchanged (_same_evidence): the role is the
    interpret model's reading of the same columns and rows, and two analyses of one
    unchanged table read it differently (about a fifth of the tables between two
    analyses), which moved its family and its service twins, and so a question's ask, from one
    analysis to the next. Read again where the table changed; a person's role edit is
    replayed after the merge as before."""
    published = {t.id: t for t in active.tables}
    held = []
    for table in tables:
        before = published.get(table.id)
        if (
            before is None
            or before.source_id != table.source_id
            or (before.role, before.label) == (table.role, table.label)
            or not _same_evidence(before, table)
        ):
            held.append(table)
            continue
        held.append(
            table.model_copy(
                update={
                    "role": before.role,
                    "time_character": before.time_character,
                    # Its name too: a family's members are told apart by their labels'
                    # common words (a label read again with one word added, "등록 프로파일(US)"
                    # for "프로파일(US)", lost the family's question back).
                    # A published label held over the analysis's; none published, or none
                    # given (an interpretation that failed), the label as read.
                    "label": before.label if before.label and table.label else table.label,
                }
            )
        )
    return held


def _confirmed_roles(
    active: KnowledgeSnapshot, tables: list[TableKnowledge]
) -> list[TableKnowledge]:
    """The role a person's confirmed family had (KnowledgeSnapshot.partitioned_families:
    one population in parts, one table's rows) given again to its members a re-analysis
    reads with another, where they are still one family read with that role: the role
    is the model's reading, and one read of two copies of a template as a dimension and
    a snapshot is no reason to lose the person's ruling (two regions' copies with
    identical columns, one read as a snapshot, had family.partitioned refused as
    family.partition_not_family). Members whose columns changed are no family
    still, and the edit is refused as before."""
    from core.knowledge.labels import table_families

    roles = {t.id: t.role for t in active.tables}
    by_id = {t.id: t for t in tables}
    given: dict[str, str] = {}
    for confirmed in active.partitioned_families:
        members = sorted(confirmed.members)
        role = {roles.get(m) for m in members}
        if len(role) != 1 or None in role or not all(m in by_id for m in members):
            continue
        [held] = role
        assert held is not None
        if all(by_id[m].role == held for m in members):
            continue
        read = [by_id[m].model_copy(update={"role": held}) for m in members]
        if any(sorted(t.id for t in f) == members for f in table_families(read)):
            given.update(dict.fromkeys(members, held))
    return [t.model_copy(update={"role": given[t.id]}) if t.id in given else t for t in tables]


@dataclass(frozen=True)
class SourceMerge:
    """A source's knowledge merged, and what this run read of each metric.

    `readings`: by metric id, this run's reading of every metric of a table it read
    whole. They are kept beside the knowledge (application.knowledge.metric_readings),
    never in it: a version means the knowledge changed, and a run that reads every
    metric as published changes none. `retried`: the run had already been merged into
    the active lineage, so it read nothing new, and its readings were recorded or lost
    with its first merge.
    """

    snapshot: KnowledgeSnapshot
    readings: dict[str, MetricAnalysisObservation] = field(default_factory=dict)
    retried: bool = False


def replace_source(
    active: KnowledgeSnapshot | None,
    fresh: KnowledgeSnapshot,
    source_id: str,
    held: frozenset[str] = frozenset(),
    *,
    observed_tables: frozenset[str] | None = None,
    prior_runs: frozenset[str] = frozenset(),
    readings: Mapping[str, MetricAnalysisObservation] | None = None,
) -> KnowledgeSnapshot:
    """merge_source's knowledge, for a caller that keeps no readings of its own."""
    return merge_source(
        active,
        fresh,
        source_id,
        held,
        observed_tables=observed_tables,
        prior_runs=prior_runs,
        readings=readings,
    ).snapshot


def merge_source(
    active: KnowledgeSnapshot | None,
    fresh: KnowledgeSnapshot,
    source_id: str,
    held: frozenset[str] = frozenset(),
    *,
    observed_tables: frozenset[str] | None = None,
    prior_runs: frozenset[str] = frozenset(),
    readings: Mapping[str, MetricAnalysisObservation] | None = None,
) -> SourceMerge:
    """`fresh` replaces everything `active` knew about `source_id`; other sources stay.

    `held`: tables this analysis failed (their profile or interpretation crashed or
    failed): what `active` knows of them stays as it is, as another source's tables do,
    rather than being replaced by a table the analysis knows nothing of. Its joins with
    tables analysed again stay too, where those still have the columns.

    Concepts are shared across sources, so they are merged by name, identifiers
    of the replaced source dropped first. Like metrics, a published concept keeps its
    name: a new analysis calling the same columns something else adds a synonym. An
    array's `_parent_id` is claimed for the concept its parent's rows are, whatever either
    analysis read it as (concepts.parent_row_references), before people's edits replay.

    Published metrics outlive a re-analysis: the model does not answer the same way
    twice, and "매출" must not change its meaning because it was asked again. A metric
    of a table that still exists keeps its definition; a different new definition is
    kept beside it as a proposal after two consecutive successful analyses find it,
    unless a person declined that definition before. Only new metrics are added outright.

    `observed_tables`: tables completely profiled and interpreted by this run. Others
    keep their proposal, and their metrics get no reading, while their table metadata is
    still merged; a partial or budget-skipped read cannot confirm or retire a proposal.
    None means all fresh tables not held.

    `readings`: by metric id, the newest reading of the active lineage, as the caller
    keeps them; a metric with none starts its two readings with this run.

    `prior_runs`: the caller's complete set of runs already part of the active lineage:
    proven activated analysis runs and the runs whose readings it keeps. The snapshot's
    short run history alone cannot identify a retry of a much older run.

    A table is named by its database and name alone: a source naming a table another
    source already holds is refused, not merged over it.
    """
    run = fresh.analysis_runs[-1] if fresh.analysis_runs else None
    before = readings or {}
    read: dict[str, MetricAnalysisObservation] = {}
    retried = False

    def observe(
        published: MetricKnowledge,
        new: MetricKnowledge | None,
        seen_runs: frozenset[str],
        computations: dict[str, MetricKnowledge],
        counted: dict[str, TableKnowledge],
    ) -> MetricKnowledge:
        nonlocal retried
        metric, reading = _observed_metric(
            published, new, run, seen_runs, computations, counted, before.get(published.id)
        )
        if reading is None:
            retried = retried or run is not None
        else:
            read[published.id] = reading
        return metric

    if active is None:
        tables = {table.id: table for table in fresh.tables}
        observed = set(tables) if observed_tables is None else set(tables) & observed_tables
        metrics = {metric.id: metric for metric in fresh.metrics}
        fresh = fresh.model_copy(
            update={
                "metrics": [
                    observe(metric, metric, prior_runs, metrics, tables)
                    if metric.table in observed
                    else metric
                    for metric in fresh.metrics
                ]
            }
        )
        return SourceMerge(_stamped(parent_row_references(fresh), run), read, retried)
    held = frozenset(held) & {t.id for t in active.tables if t.source_id == source_id}
    if held:
        fresh = _without(fresh, held)
    owner = {t.id: t.source_id for t in active.tables}
    clash = sorted(t.id for t in fresh.tables if owner.get(t.id, source_id) != source_id)
    if clash:
        raise SourceConflict(
            f"다른 소스가 이미 같은 이름의 테이블을 읽습니다: {', '.join(clash)}. "
            "한 테이블은 한 소스에서만 읽습니다."
        )
    replaced = {t.id for t in active.tables if t.source_id == source_id and t.id not in held}
    fresh_tables = {t.id for t in fresh.tables}
    observed = fresh_tables if observed_tables is None else fresh_tables & observed_tables
    gone = replaced | fresh_tables

    def keeps(table_id: str) -> bool:
        return table_id not in gone

    concepts = {}
    fresh_concepts = _keep_names(active.concepts, fresh.concepts)
    for concept in active.concepts:
        kept = [i for i in concept.identifiers if keeps(column_parts(i)[0])]
        # A type a document introduced is not the analysis's to drop.
        if kept or concept.source:
            concepts[concept.name] = concept.model_copy(update={"identifiers": kept})
    for concept in fresh_concepts:
        if concept.name in concepts:
            merged = concepts[concept.name]
            concepts[concept.name] = merged.model_copy(
                update={
                    "identifiers": sorted(set(merged.identifiers) | set(concept.identifiers)),
                    "synonyms": sorted(set(merged.synonyms) | set(concept.synonyms)),
                }
            )
        else:
            concepts[concept.name] = concept
    fresh_metrics = {m.id: m for m in fresh.metrics}
    # A proposed ratio will use the definitions the merged snapshot actually keeps:
    # published denominators stay, while new or formerly invalid ones take this read.
    computations = {
        **fresh_metrics,
        **{m.id: m for m in active.metrics if m.status != "invalid"},
    }
    counted = {**{t.id: t for t in active.tables}, **{t.id: t for t in fresh.tables}}
    seen_runs = prior_runs | frozenset(active.analysis_runs)
    metrics = [m for m in active.metrics if keeps(m.table)]
    for published in active.metrics:
        if keeps(published.table) or published.table not in fresh_tables:
            continue
        new = fresh_metrics.pop(published.id, None)
        if published.status == "invalid" and new is not None:
            # Nothing usable was published; replacing it still records which table
            # this run successfully read, without any proposal confirmation.
            metrics.append(
                observe(new, new, seen_runs, computations, counted)
                if published.table in observed
                else new
            )
            continue
        metrics.append(
            observe(published, new, seen_runs, computations, counted)
            if published.table in observed
            else published
        )
    # A table's rows as counted: the fresh analysis's for the tables it read.
    metrics = _one_per_definition(
        [
            *metrics,
            *(
                observe(metric, metric, seen_runs, computations, counted)
                if metric.table in observed
                else metric
                for metric in fresh_metrics.values()
            ),
        ],
        {m.id for m in active.metrics},
        counted,
    )
    published = {(t.id, c.name): c for t in active.tables for c in t.columns}
    tables = [
        table.model_copy(
            update={
                "columns": [
                    _carried(column, published.get((table.id, column.name)))
                    for column in table.columns
                ]
            }
        )
        for table in fresh.tables
    ]
    tables = _held_unique_sets(active, _confirmed_roles(active, _held_roles(active, tables)))
    held_concepts = _held_identities(active, tables, concepts)
    joins = [j for j in active.joins if keeps(j.child_table) and keeps(j.parent_table)]
    joins += _held_joins(active, fresh, held) + fresh.joins
    known = {j.id for j in joins}
    merged = fresh.model_copy(
        update={
            # A republish of the same run is one run.
            "analysis_runs": list(dict.fromkeys([*active.analysis_runs, *fresh.analysis_runs]))[
                -20:
            ],
            "tables": [t for t in active.tables if keeps(t.id)] + tables,
            "joins": joins,
            # Of the tables analysed again they are read again, on the joins as merged
            # (same_rows.measure_same_rows, after people's corrections replay).
            "same_rows": [
                fact
                for f in active.same_rows
                if keeps(f.table) and (fact := f.of_paths(known.issuperset)) is not None
            ],
            "same_rows_read": active.same_rows_read,
            "shared_axes": [
                a for a in active.shared_axes if keeps(a.table) and keeps(a.other_table)
            ]
            + fresh.shared_axes,
            "shared_domains": [
                d for d in active.shared_domains if keeps(d.table) and keeps(d.other_table)
            ]
            + fresh.shared_domains,
            "unconfirmed_pairs": [
                d for d in active.unconfirmed_pairs if keeps(d.table) and keeps(d.other_table)
            ]
            + fresh.unconfirmed_pairs,
            "code_domains": [d for d in active.code_domains if keeps(d.table)] + fresh.code_domains,
            "code_sets": [s for s in active.code_sets if keeps(s.table)] + fresh.code_sets,
            "concepts": sorted(held_concepts.values(), key=lambda c: c.name),
            "metrics": metrics,
            "definition_pairs": _definition_pairs(active, fresh, keeps, metrics),
            # Terms belong to the project's users, not to an analysis: they stay.
            "terms": active.terms,
            "relation_types": active.relation_types,
            "edits": _bound_no_value_edits(active),
            "source_context": {**active.source_context, **fresh.source_context},
            "schema_version": max(active.schema_version, fresh.schema_version),
            # Analysis replaces source observations, not the project's reviewed
            # identifier aliases or identity-issuer approvals.
            "table_aliases": {**fresh.table_aliases, **active.table_aliases},
            "identity_scopes": {**fresh.identity_scopes, **active.identity_scopes},
            "reference_reviews": list(
                {
                    r.key: r
                    for r in sorted(
                        [*active.reference_reviews, *fresh.reference_reviews],
                        key=lambda review: review.revision,
                    )
                }.values()
            ),
        }
    )
    alive = {table.id for table in merged.tables}
    scopes = dict(merged.identity_scopes)
    fresh_reviews = {r.key: r for r in fresh.reference_reviews}
    for review in active.reference_reviews:
        newer = fresh_reviews.get(review.key)
        if (
            review.outcome == "linked"
            and review.source_id == source_id
            and review.table not in held
            and newer is not None
            and newer.revision >= review.revision
        ):
            key = binding_key(review.concept, review.table, review.columns)
            if scopes.get(key) == review.scope:
                scopes.pop(key)
                if key in fresh.identity_scopes:
                    scopes[key] = fresh.identity_scopes[key]
    merged = merged.model_copy(
        update={
            "table_aliases": {
                old: new for old, new in merged.table_aliases.items() if new in alive
            },
            "identity_scopes": {
                key: scope for key, scope in scopes.items() if json.loads(key)[1] in alive
            },
            "reference_reviews": [r for r in merged.reference_reviews if r.table in alive],
        }
    )
    return SourceMerge(_stamped(parent_row_references(merged), run), read, retried)


def reading_key(
    metric: MetricKnowledge,
    *,
    metrics: Mapping[str, MetricKnowledge],
    tables: Mapping[str, TableKnowledge],
) -> str:
    """A metric's computation as an analysis reading names it (MetricAnalysisObservation's
    keys): on its table's evidence, a ratio by its denominator's computation."""
    return fingerprint(
        [
            "metric-analysis-1",
            definition_key(metric, table=metric.table, metrics=metrics, tables=tables),
        ]
    )


def _observed_metric(
    published: MetricKnowledge,
    new: MetricKnowledge | None,
    run: str | None,
    seen_runs: frozenset[str],
    metrics: dict[str, MetricKnowledge],
    tables: dict[str, TableKnowledge],
    before: MetricAnalysisObservation | None,
) -> tuple[MetricKnowledge, MetricAnalysisObservation | None]:
    """One table successfully read: its reading, and a definition proposed only when
    the reading repeats `before`, the newest one of the active lineage.

    Retrying a run that already contributed to the active lineage cannot add another
    confirmation or replace a later run's decision: the metric stays as published, with
    no reading. A different current computation invalidates the earlier basis,
    including a definition or denominator changed by a person.
    """
    if run is not None and (
        run in seen_runs
        or (before is not None and (run == before.run_id or run in before.confirmations))
    ):
        return published, None

    def key(metric: MetricKnowledge | MetricComputation) -> str:
        if isinstance(metric, MetricComputation):
            metric = published.model_copy(
                update={field: getattr(metric, field) for field in MetricComputation.model_fields}
            )
        return reading_key(metric, metrics=metrics, tables=tables)

    basis = key(published)
    proposed = key(new) if new is not None and new.status == "valid" else ""
    differs = bool(
        proposed and proposed != basis and all(proposed != key(d) for d in published.declined)
    )
    confirmations: list[str] = []
    if differs and run is not None:
        if before is not None and (before.basis_key, before.proposal_key) == (basis, proposed):
            confirmations = list(dict.fromkeys(before.confirmations))
        confirmations = [*confirmations, run][-2:]
    observation = (
        MetricAnalysisObservation(
            run_id=run,
            basis_key=basis,
            proposal_key=proposed if differs else "",
            confirmations=confirmations,
        )
        if run is not None
        else None
    )
    confirmed = len(confirmations) == 2
    return published.model_copy(
        update={
            "proposed": new if confirmed else None,
            "proposed_by": run if confirmed else None,
            # Measurements of a different (even unconfirmed) definition are not the
            # published computation's measurements.
            **(measured(new) if new is not None and proposed == basis else {}),
        }
    ), observation


def _without(fresh: KnowledgeSnapshot, held: frozenset[str]) -> KnowledgeSnapshot:
    """`fresh` with nothing of the `held` tables: their knowledge is the active one's."""
    metrics = {metric.id: metric.table for metric in fresh.metrics}
    return fresh.model_copy(
        update={
            "tables": [t for t in fresh.tables if t.id not in held],
            "metrics": [m for m in fresh.metrics if m.table not in held],
            "joins": [
                j for j in fresh.joins if j.child_table not in held and j.parent_table not in held
            ],
            "shared_axes": [
                a for a in fresh.shared_axes if a.table not in held and a.other_table not in held
            ],
            "shared_domains": [
                d for d in fresh.shared_domains if d.table not in held and d.other_table not in held
            ],
            "unconfirmed_pairs": [
                d
                for d in fresh.unconfirmed_pairs
                if d.table not in held and d.other_table not in held
            ],
            "code_domains": [d for d in fresh.code_domains if d.table not in held],
            "code_sets": [s for s in fresh.code_sets if s.table not in held],
            "definition_pairs": [
                p
                for p in fresh.definition_pairs
                if all(metrics.get(i) not in held for i in p.metrics)
            ],
        }
    )


def _definition_pairs(
    active: KnowledgeSnapshot,
    fresh: KnowledgeSnapshot,
    keeps: Callable[[str], bool],
    metrics: list[MetricKnowledge],
) -> list[DefinitionPair]:
    """The active version's pairs whose two metrics stay: what they measured and the
    person's decision, read again by the analysis on the knowledge as published
    (definitions.measure_definition_pairs, after people's corrections replay)."""
    ids = {m.id for m in metrics}
    return [p for p in active.definition_pairs if all(i in ids for i in p.metrics)]


def _held_joins(
    active: KnowledgeSnapshot, fresh: KnowledgeSnapshot, held: frozenset[str]
) -> list[JoinKnowledge]:
    """The active joins between a held table and one analysed again (fresh), where that
    table still has the join's columns: the analysis could not measure them again."""
    columns = {t.id: {c.name for c in t.columns} for t in fresh.tables}
    kept = []
    for join in active.joins:
        sides = {join.child_table, join.parent_table}
        other = sides - held
        if not sides & held or len(other) != 1:
            continue
        [table] = other
        if table not in columns:
            continue
        used = (
            {c for c, _ in join.pairs}
            if table == join.child_table
            else {p for _, p in join.pairs} | {c for c, _ in join.parent_conditions}
        )
        if used <= columns[table]:
            kept.append(join)
    return kept


def _carried(column: ColumnKnowledge, old: ColumnKnowledge | None) -> ColumnKnowledge:
    """A fresh column, keeping what people decided about the published one.

    A value a person declined to exclude by is neither proposed nor applied again. An
    exclusion the latest analysis no longer finds is not dropped in silence, nor kept
    in force unchecked: it waits as a proposal, for approval to keep or remove.
    """
    if old is None:
        return column
    declined = old.declined_exclusions
    update: dict = {"declined_exclusions": declined}
    if old.excludes_rows_when is not None and old.excludes_rows_when in (
        column.excludes_rows_when,
        column.proposed_exclusion,
    ):
        # Whom a rule is about, as a person confirmed it, holds while the rule does.
        update["exclusion_scope"] = old.exclusion_scope
        if old.exclusion_scope is not None:
            update |= NO_SCOPE_PROPOSAL
    if column.excludes_rows_when in declined:
        update["excludes_rows_when"] = None
    if column.proposed_exclusion in declined:
        update["proposed_exclusion"] = None
    applied = update.get("excludes_rows_when", column.excludes_rows_when)
    proposed = update.get("proposed_exclusion", column.proposed_exclusion)
    if applied is None and proposed is None and old.excludes_rows_when not in (None, *declined):
        update["proposed_exclusion"] = old.excludes_rows_when
    if update.get("proposed_exclusion", proposed) is None and applied is None:
        update |= NO_SCOPE_PROPOSAL  # no rule left to be about anyone
    return column.model_copy(
        update=update | _carried_no_value(column, old) | _carried_dynamics(column, old)
    )


def _carried_dynamics(column: ColumnKnowledge, old: ColumnKnowledge) -> dict:
    """What the version before measured of its values' dynamics, for a column this analysis
    did not measure (semantics.measure_semantics, before the merge, reads within a budget):
    the values it still holds. Of the same code dictionary, every one measured: they were
    its codes (dynamics.dynamics_columns), whatever the profile's sample saw this time."""
    if column.value_dynamics or not old.value_dynamics:
        return {}
    if column.code_domain and column.code_domain == old.code_domain:
        return {"value_dynamics": dict(old.value_dynamics)}
    held = set(column.values)
    return {"value_dynamics": {v: d for v, d in old.value_dynamics.items() if v in held}}


def _carried_no_value(column: ColumnKnowledge, old: ColumnKnowledge) -> dict:
    """The fresh column's "no value" proposal, as people decided on the published one: a
    declined marker is not proposed again, and a marker in force the analysis no longer
    measures waits as a proposal (a person's confirmation, replayed, keeps it)."""
    same_basis = (column.type, column.source_description) == (old.type, old.source_description)
    declined = old.declined_no_value_markers if same_basis else []
    update: dict = {"declined_no_value_markers": declined, "value_decisions": old.value_decisions}
    proposed = column.proposed_no_value_marker
    decided = {d.value for d in old.value_decisions} if same_basis else set()
    if proposed in decided:
        proposed = None
        update |= {"proposed_no_value_marker": None, "proposed_no_value_share": None}
    if proposed in declined:
        proposed = None
        update |= {"proposed_no_value_marker": None, "proposed_no_value_share": None}
    if (
        proposed is None
        and same_basis
        and old.no_value_marker not in (None, *declined)
        and not defined_code(
            column.source_description, old.no_value_marker, column.source_value_meanings
        )
    ):
        update |= {"no_value_marker": old.no_value_marker}
    return update


def _bound_no_value_edits(snapshot: KnowledgeSnapshot) -> list[dict]:
    """Bind legacy decisions to their old evidence before replacing source observations."""
    columns = {(t.id, c.name): (t, c) for t in snapshot.tables for c in t.columns}
    edits = []
    for raw in snapshot.edits:
        table = raw.get("table")
        pair = columns.get((snapshot.table_aliases.get(table, table), raw.get("column")))
        if (
            raw.get("kind") == "column.update"
            and pair
            and not raw.get("no_value_basis")
            and any(raw.get(k) is not None for k in ("no_value_marker", "declined_no_value_marker"))
        ):
            raw = {**raw, "no_value_basis": no_value_basis(*pair)}
        edits.append(raw)
    return edits


def _stamped(snapshot: KnowledgeSnapshot, run: str | None) -> KnowledgeSnapshot:
    """Name `run` on the exclusions, whom they are about and the "no value" markers it
    proposed; kept proposals keep the run that made them."""
    return snapshot.model_copy(
        update={
            "tables": [
                table.model_copy(
                    update={"columns": [_stamped_column(column, run) for column in table.columns]}
                )
                for table in snapshot.tables
            ]
        }
    )


def _stamped_column(column: ColumnKnowledge, run: str | None) -> ColumnKnowledge:
    update = {}
    if column.proposed_exclusion is not None and column.proposed_exclusion_by is None:
        update["proposed_exclusion_by"] = run
    if column.proposed_no_value_marker is not None and column.proposed_no_value_marker_by is None:
        update["proposed_no_value_marker_by"] = run
    if column.proposed_exclusion_scope is not None and column.proposed_exclusion_scope_by is None:
        update["proposed_exclusion_scope_by"] = run
    return column.model_copy(update=update) if update else column


def _keep_names(published: list[Concept], fresh: list[Concept]) -> list[Concept]:
    """A fresh concept claiming mostly what one published concept claims takes its name."""
    owner = {i: c for c in published for i in c.identifiers}
    names = {c.name for c in published}
    kept = []
    for concept in fresh:
        votes = Counter(owner[i].name for i in concept.identifiers if i in owner)
        if concept.name in names or not votes:
            kept.append(concept)
            continue
        name, _ = votes.most_common(1)[0]
        old = next(c for c in published if c.name == name)
        synonyms = [concept.label, *concept.synonyms]
        kept.append(
            concept.model_copy(
                update={
                    "name": name,
                    "label": old.label,
                    "synonyms": sorted({*old.synonyms, *synonyms} - {old.label}),
                }
            )
        )
    return kept


def measured(newer: MetricKnowledge) -> dict[str, object]:
    """What an analysis measured of a metric, for the published one of the same definition
    it is kept as: under its own id or folded into the published one under another name
    (_fold), the newer measurement wins where it has one. The other fields of a published
    metric are its words or a person's (its names, its caveats), or checked again after
    the merge (its status: verify.verify_changed). Its whole count read off its definition
    (denominator_scope) is the newer reading's where it has one, so a metric published
    before the reading was asked takes it."""
    found: dict[str, object] = {}
    if newer.time_semantics is not None:
        found["time_semantics"] = newer.time_semantics
    if newer.denominator_scope is not None:
        found["denominator_scope"] = newer.denominator_scope
    return found


def _definition(metric: MetricKnowledge | MetricComputation) -> tuple:
    return definition_key(metric, table=metric.table if isinstance(metric, MetricKnowledge) else "")


def _one_per_definition(
    metrics: list[MetricKnowledge],
    published: set[str],
    tables: dict[str, TableKnowledge] | None = None,
) -> list[MetricKnowledge]:
    """A second metric computing the same thing is a second name for it, not a new metric.

    The model names metrics differently from one analysis to the next ("총 매출액",
    "총 결제금액"); the first one, the published one, stays and takes the new ones'
    names as synonyms. A published metric is never folded into another here: two
    published metrics that now compute alike (a ratio an older writer saved as its
    numerator, its proposal waiting) keep what is proposed for each; those no person
    named and nothing waits on are made one after the merge (namesakes.fold_published).

    A ratio divided by a metric folded away is divided by the one it was folded into:
    the new analysis's "paying users" folded into the published one leaves the new ARPPU
    divided by the published id, not by an id no longer in the knowledge. Divided so, it
    may compute what a published ratio does, and is folded into it in turn.

    A count of a table's rows is one definition however keyed (counted.counts_rows, on
    `tables` as counted): the published "등록 완료 단말 수" by the key takes the new "등록
    시작 단말 수" by a second identifier, of one condition, as a name of its own.
    """
    while True:
        kept, folded = _fold(metrics, published, tables or {})
        if not folded:
            return kept
        metrics = [_divided_as_folded(m, folded) for m in kept]


def _counted_definition(
    metric: MetricKnowledge,
    tables: dict[str, TableKnowledge],
    by_id: dict[str, MetricKnowledge],
) -> tuple:
    """_definition, a count of the table's rows one however keyed (counts_rows), and a
    ratio's denominator by its definition so read, not by its id."""
    return definition_key(metric, table=metric.table, metrics=by_id, tables=tables)


def _fold(
    metrics: list[MetricKnowledge], published: set[str], tables: dict[str, TableKnowledge]
) -> tuple[list[MetricKnowledge], dict[str, str]]:
    """One pass of _one_per_definition, and each id folded away -> the id it went into."""
    kept: list[MetricKnowledge] = []
    # By definition as written, then as counted: one of the same definition as written is
    # folded into that one, before another counting the rows by another key (a ratio
    # divided by it then meets a published ratio divided by the same id).
    first: dict[tuple, int] = {}
    counted: dict[tuple, int] = {}
    folded: dict[str, str] = {}
    by_id = {m.id: m for m in metrics}
    for metric in metrics:
        key = (metric.table, metric.status, _definition(metric))
        rows = (metric.table, metric.status, _counted_definition(metric, tables, by_id))
        if (key not in first and rows not in counted) or metric.id in published:
            first.setdefault(key, len(kept))
            counted.setdefault(rows, len(kept))
            kept.append(metric)
            continue
        at = first[key] if key in first else counted[rows]
        folded[metric.id] = kept[at].id
        names = [metric.label, *metric.synonyms]
        synonyms = [*kept[at].synonyms, *(n for n in names if n != kept[at].label)]
        # The folded one is the newer analysis's (the published come first): what it
        # measured of this definition is kept, as under one id.
        kept[at] = kept[at].model_copy(
            update={"synonyms": list(dict.fromkeys(synonyms)), **measured(metric)}
        )
    return kept, folded


def _divided_as_folded(metric: MetricKnowledge, folded: dict[str, str]) -> MetricKnowledge:
    update: dict[str, object] = {}
    if metric.divide_by in folded:
        update["divide_by"] = folded[metric.divide_by]
    if metric.proposed is not None and metric.proposed.divide_by in folded:
        update["proposed"] = metric.proposed.model_copy(
            update={"divide_by": folded[metric.proposed.divide_by]}
        )
    return metric.model_copy(update=update) if update else metric
