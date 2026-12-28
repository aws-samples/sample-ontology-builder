"""Anonymous membership worlds, without compiler or SQL-derived expectations."""

import hashlib
import json
from datetime import UTC, date, datetime

from core.analysis.interpret import Filter
from core.knowledge.model import (
    ColumnKnowledge,
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
)
from core.query.spec import (
    ColumnRef,
    Condition,
    Dimension,
    Measure,
    Membership,
    MembershipBridge,
    Period,
    QuerySpec,
    Top,
)
from oracle.generator import Chooser, Example, RandomChooser, World

FACTS = "o.membership_facts"
ITEMS = "o.membership_items"
ENTITIES = "o.membership_entities"
BRIDGE = "o.membership_bridge"
CATEGORIES = "o.membership_categories"
FACT_ITEM = "membership.fact_item"
ITEM_ENTITY = "membership.item_entity"
BRIDGE_ENTITY = "membership.bridge_entity"
BRIDGE_CATEGORY = "membership.bridge_category"
SOURCE = "membership-source"
PROJECT = "membership-oracle"


def _column(name, kind, role, **fields):
    return ColumnKnowledge(name=name, type=kind, role=role, **fields)


def _table(name, columns, *, key=("id",), role="dimension", **fields):
    database, physical = name.split(".")
    return TableKnowledge(
        id=name,
        source_id=SOURCE,
        database=database,
        name=physical,
        role=role,
        columns=columns,
        key_columns=list(key),
        key_verified=bool(key),
        **fields,
    )


def relationship(identifier, child, parent, pairs, conditions=()):
    """Write the registration's wire contract, not a compiler binding."""
    child_columns = {column.name: column.type for column in child.columns}
    parent_columns = {column.name: column.type for column in parent.columns}
    return JoinKnowledge(
        id=identifier,
        child_table=child.id,
        parent_table=parent.id,
        pairs=list(pairs),
        parent_conditions=list(conditions),
        cardinality="N:1",
        parent_unique=True,
        coverage=1.0,
        parent_repeats=0,
        inner_safe=False,
        verification={
            "project_id": PROJECT,
            "source_id": SOURCE,
            "contract": "raw-equality-v1",
            "signature": hashlib.sha256(
                json.dumps(["raw-equality-v1", list(pairs), list(conditions)]).encode()
            ).hexdigest(),
            "measured_at": datetime(2026, 9, 26, tzinfo=UTC),
            "child_sampled": False,
            "parent_complete": True,
            "child_types": {left: child_columns[left] for left, _ in pairs},
            "parent_types": {
                name: parent_columns[name]
                for name in {*[right for _, right in pairs], *[name for name, _ in conditions]}
            },
        },
    )


def membership_world(*, named=True, rich=False) -> Example:
    def blocked():
        return _column(
            "blocked", "string", "attribute", excludes_rows_when="Y", exclusion_scope="row"
        )

    facts = _table(
        FACTS,
        [
            _column("id", "bigint", "identifier"),
            _column("item", "bigint", "identifier"),
            _column("day", "date", "time"),
            _column("kind", "string", "attribute"),
            blocked(),
        ],
        role="event",
        earliest_date="2026-06-01",
        newest_date="2026-08-31",
    )
    items = _table(
        ITEMS,
        [
            _column("id", "bigint", "identifier"),
            _column("entity", "bigint", "identifier"),
            blocked(),
        ],
    )
    entities = _table(ENTITIES, [_column("id", "bigint", "identifier"), blocked()])
    bridge = _table(
        BRIDGE,
        [
            _column("entity", "bigint", "identifier"),
            _column("category", "bigint", "identifier"),
            blocked(),
        ],
        key=(),
        role="event",
    )
    categories = _table(
        CATEGORIES,
        [_column("id", "bigint", "identifier"), _column("name", "string", "attribute"), blocked()],
        names={"id": "name"} if named else {},
    )
    joins = [
        relationship(FACT_ITEM, facts, items, [("item", "id")]),
        relationship(ITEM_ENTITY, items, entities, [("entity", "id")]),
        relationship(BRIDGE_ENTITY, bridge, entities, [("entity", "id")]),
        relationship(BRIDGE_CATEGORY, bridge, categories, [("category", "id")]),
    ]
    snapshot = KnowledgeSnapshot(
        project_id=PROJECT,
        version=1,
        created_at=datetime(2026, 9, 27, tzinfo=UTC),
        analysis_runs=[],
        tables=[facts, items, entities, bridge, categories],
        joins=joins,
        code_domains=[],
        concepts=[],
        metrics=[
            MetricKnowledge(
                id="membership.fact_count",
                name="fact_count",
                label="facts",
                table=FACTS,
                aggregation="count_distinct",
                target_column="id",
                time_column="day",
                status="valid",
            )
        ],
    )
    rows = {
        FACTS: [
            (1, 10, date(2026, 7, 1), "A", "N"),
            (2, 10, date(2026, 7, 2), "B", "N"),
            (3, 20, date(2026, 7, 3), "A", "N"),
        ],
        ITEMS: [(10, 1, "N"), (20, 2, "N")],
        ENTITIES: [(1, "N"), (2, "N")],
        BRIDGE: [(1, 100, "N"), (1, 200, "N"), (1, 100, "N"), (2, 100, "N")],
        CATEGORIES: [(100, "same", "N"), (200, "same", "N")],
    }
    if rich:
        rows[FACTS] += [
            (4, 30, date(2026, 7, 1), "A", "N"),
            (5, 99, date(2026, 7, 1), "B", "N"),
            (6, None, date(2026, 7, 1), "A", "N"),
            (7, 40, date(2026, 7, 1), "B", "N"),
            (8, 10, date(2026, 7, 1), "A", "Y"),
            (9, 50, date(2026, 7, 1), "A", "N"),
            (10, 60, date(2026, 7, 1), "A", "N"),
        ]
        rows[ITEMS] += [(30, 3, "N"), (40, 4, "N"), (50, 5, "Y"), (60, 6, "N")]
        rows[ENTITIES] += [(3, "N"), (4, "Y"), (5, "N"), (6, "N")]
        rows[BRIDGE] += [
            (1, 999, "N"),
            (2, 300, "N"),
            (3, 400, "N"),
            (1, 300, "Y"),
            (4, 100, "N"),
            (5, 100, "N"),
            (99, 100, "N"),
            (None, 100, "N"),
            (1, None, "N"),
            (1, 100, None),
        ]
        rows[CATEGORIES] += [(300, None, "N"), (400, "excluded", "Y"), (500, "unused", "N")]
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric="membership.fact_count", label="facts")],
        dimensions=[
            Dimension(
                table=CATEGORIES,
                column="id",
                label="category",
                membership=Membership(
                    version=1,
                    entity=ColumnRef(table=ENTITIES, column="id", via=[FACT_ITEM, ITEM_ENTITY]),
                    bridge=MembershipBridge(
                        table=BRIDGE, entity_join=BRIDGE_ENTITY, category_join=BRIDGE_CATEGORY
                    ),
                    time_basis="current",
                    null_policy="keep",
                ),
            )
        ],
    )
    return Example(World(snapshot, rows), spec, {"membership.current", "membership.two_hops"})


def membership_example(chooser: Chooser) -> Example:
    example = membership_world(named=chooser.chance(0.5))
    base = 9_007_199_254_740_992 if chooser.chance(0.3) else 0
    entities = list(range(base + 1, base + chooser.int(2, 5) + 1))
    categories = list(range(base + 101, base + chooser.int(102, 106)))
    items = list(range(base + 11, base + chooser.int(12, 17)))
    rows = example.world.rows
    rows[ENTITIES] = [(key, chooser.pick(["N", "N", "N", "Y"])) for key in entities]
    rows[CATEGORIES] = [
        (key, chooser.pick(["same", "other", None]), chooser.pick(["N", "N", "N", "Y"]))
        for key in categories
    ]
    rows[ITEMS] = [
        (key, chooser.pick([*entities, None, base + 999]), chooser.pick(["N", "N", "N", "Y"]))
        for key in items
    ]
    rows[FACTS] = [
        (
            base + index + 1001,
            chooser.pick([*items, None, base + 999]),
            date(2026, 7, chooser.int(1, 4)),
            chooser.pick(["A", "B"]),
            chooser.pick(["N", "N", "N", "Y"]),
        )
        for index in range(chooser.int(0, 12))
    ]
    rows[BRIDGE] = [
        (
            chooser.pick([*entities, None, base + 999]),
            chooser.pick([*categories, None, base + 999]),
            chooser.pick(["N", "N", "N", "Y"]),
        )
        for _ in range(chooser.int(0, 15))
    ]
    if rows[BRIDGE]:
        rows[BRIDGE] += rows[BRIDGE][: chooser.int(1, len(rows[BRIDGE]))]
        example.features.add("membership.duplicate_pair")
    if chooser.chance(0.5):
        example.spec.filters = [Condition(table=FACTS, column="kind", op="=", value="A")]
        example.features.add("membership.fact_filter")
    if chooser.chance(0.5):
        metric = example.world.snapshot.metrics[0]
        example.world.snapshot = example.world.snapshot.model_copy(
            update={
                "metrics": [
                    metric.model_copy(
                        update={"filters": [Filter(column="kind", op="!=", value="B")]}
                    )
                ]
            }
        )
        example.features.add("membership.metric_filter")
    if chooser.chance(0.4):
        # Kept categories, by name (a key no knowledge confirms is a guessed code, refused
        # before any SQL): a fact in none of them is not asked of.
        kept = (
            Condition(table=CATEGORIES, column="name", op="=", value="same")
            if chooser.chance(0.5)
            else Condition(table=CATEGORIES, column="name", op="in", value=["same", "other"])
        )
        example.spec.filters = [*example.spec.filters, kept]
        example.features.add("membership.kept_categories")
    if chooser.chance(0.5):
        example.spec.period = Period(start=date(2026, 7, 2), end=date(2026, 7, 3))
        example.features.add("membership.fact_period")
    if chooser.chance(0.5):
        example.spec.top = Top(n=chooser.int(1, 3), lowest=chooser.chance(0.5))
        example.features.add("membership.top")
    if base:
        example.features.add("membership.wide_key")
    if len(example.spec.filters) > 1 and chooser.chance(0.5):
        # Drawn last, so that the rest of each draw is what it was.
        example.spec.filters = example.spec.filters[::-1]
        example.features.add("membership.category_first")
    return example


def membership_draws(n: int, seed: int = 0):
    for index in range(n):
        draw_seed = seed * 1_000_003 + index
        yield draw_seed, membership_example(RandomChooser(draw_seed))
