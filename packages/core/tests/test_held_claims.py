"""Over a re-analysis of unchanged tables, what a table is stays what it was (its label,
the concept its rows are), references into one population of a concept stay aligned,
and a candidate that unsettles them is flagged. Synthetic tables only."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, join, snapshot, table

from core.knowledge.concepts import derive_concepts
from core.knowledge.merge import replace_source
from core.knowledge.model import Concept
from core.knowledge.stability import concept_regressions, dropped_bindings

DEVICES, HEALTH, LOGS = "d.devices", "d.health", "d.logs"


def devices(**extra):
    return table(
        DEVICES,
        [column("id", "string", "identifier"), column("model", "string", "dimension")],
        role="dimension",
        label="단말",
        key_columns=["id"],
        key_verified=True,
        rows=100,
        **extra,
    )


def health(label="헬스 스냅샷", **extra):
    return table(
        HEALTH,
        [
            column("id", "string", "identifier"),
            column("deviceid", "string", "identifier"),
            column("score", "bigint", "measure"),
        ],
        role="snapshot",
        label=label,
        key_columns=["id"],
        key_verified=True,
        unique_sets=[["deviceid"]],
        rows=100,
        **extra,
    )


def logs():
    return table(
        LOGS,
        [column("log_id", "string", "identifier"), column("deviceid", "string", "identifier")],
        key_columns=["log_id"],
        key_verified=True,
        rows=1000,
    )


def joined(**fields):
    found = join(LOGS, DEVICES, ("deviceid", "id"))
    return found.model_copy(update={"coverage": 0.99, "parent_unique": True, **fields})


def knowledge(concepts, *, label="헬스 스냅샷", joins_=None, extra_columns=False):
    tables = [devices(), health(label=label), logs()]
    if extra_columns:
        tables[1] = tables[1].model_copy(
            update={"columns": [*tables[1].columns, column("battery", "bigint", "measure")]}
        )
    known = snapshot(
        tables,
        joins_ if joins_ is not None else [joined()],
        schema_version=3,
        identifier_format="scoped-v1",
        identifier_manifest="reviewed-manifest",
    )
    return derive_concepts(
        known.model_copy(update={"concepts": concepts, "analysis_runs": ["run"]})
    )


PUBLISHED = [
    Concept(
        name="device",
        label="단말",
        identifiers=[f"{DEVICES}.id", f"{HEALTH}.deviceid", f"{LOGS}.deviceid"],
    ),
    Concept(name="health_score", label="헬스", identifiers=[f"{HEALTH}.id"]),
]
# The next analysis drops the snapshot's own concept: its unique device id then reads it
# as a device identity.
CHURNED = [
    Concept(
        name="device",
        label="단말",
        identifiers=[f"{DEVICES}.id", f"{HEALTH}.deviceid", f"{LOGS}.deviceid"],
    ),
]


def identities(snap):
    return {(c.name, b.table): b.columns for c in snap.concepts for b in c.bindings if b.identity}


def test_an_unchanged_table_keeps_its_label_and_its_own_concept():
    active = knowledge(PUBLISHED)
    fresh = knowledge(CHURNED, label="단말 헬스 점수 스냅샷")
    merged = derive_concepts(replace_source(active, fresh, "s"))
    assert identities(merged)[("health_score", HEALTH)] == ["id"]
    assert ("device", HEALTH) not in identities(merged)
    assert [t.label for t in merged.tables if t.id == HEALTH] == ["헬스 스냅샷"]
    assert concept_regressions(active, merged) == []


def test_a_changed_table_is_read_again():
    active = knowledge(PUBLISHED)
    fresh = knowledge(CHURNED, label="단말 헬스 점수 스냅샷", extra_columns=True)
    merged = derive_concepts(replace_source(active, fresh, "s"))
    assert [t.label for t in merged.tables if t.id == HEALTH] == ["단말 헬스 점수 스냅샷"]
    assert ("device", HEALTH) in identities(merged)


def test_references_into_one_population_of_identities_stay_aligned():
    # The churned reading: two device identity tables, joined one to one on their keys.
    one_to_one = join(HEALTH, DEVICES, ("deviceid", "id")).model_copy(
        update={"cardinality": "1:1", "coverage": 1.0, "parent_unique": True}
    )
    to_health = join(LOGS, HEALTH, ("deviceid", "deviceid")).model_copy(
        update={"id": "logs->health", "coverage": 0.99, "parent_unique": True}
    )
    churned = knowledge(CHURNED, joins_=[joined(), to_health, one_to_one])
    [device] = [c for c in churned.concepts if c.name == "device"]
    [ref] = [b for b in device.bindings if b.table == LOGS]
    assert ref.aligned and ref.join == joined().id  # the identity most references reach
    # Not one population (no 1:1 join between them): left for review, as before.
    apart = knowledge(CHURNED, joins_=[joined(), to_health])
    [device] = [c for c in apart.concepts if c.name == "device"]
    assert not next(b for b in device.bindings if b.table == LOGS).aligned


def test_a_candidate_that_unsettles_unchanged_tables_is_flagged():
    active = knowledge(PUBLISHED)
    to_health = join(LOGS, HEALTH, ("deviceid", "deviceid")).model_copy(
        update={"id": "logs->health", "coverage": 0.99, "parent_unique": True}
    )
    candidate = knowledge(CHURNED, joins_=[joined(), to_health])
    said = concept_regressions(active, candidate)
    assert "identity device d.health(deviceid)" in said
    assert "unaligned device d.logs(deviceid)" in said


KEY = "d.products"


def test_a_held_composite_identity_keeps_another_concepts_reference_to_a_part_of_it():
    products = table(
        "d.products",
        [
            column("game_id", "string", "identifier"),
            column("product_id", "string", "identifier"),
            column("price", "bigint", "measure"),
        ],
        role="dimension",
        label="상품",
        key_columns=["game_id", "product_id"],
        key_verified=True,
        rows=50,
    )
    concepts = [
        Concept(
            name="product",
            label="상품",
            identifiers=["d.products.game_id", "d.products.product_id"],
        ),
        Concept(name="game", label="게임", identifiers=[f"{KEY}.game_id"]),
    ]

    def known():
        made = snapshot(
            [products],
            schema_version=3,
            identifier_format="scoped-v1",
            identifier_manifest="reviewed-manifest",
        )
        return derive_concepts(
            made.model_copy(update={"concepts": concepts, "analysis_runs": ["r"]})
        )

    merged = derive_concepts(replace_source(known(), known(), "s"))
    [game] = [c for c in merged.concepts if c.name == "game"]
    assert game.identifiers == ["d.products.game_id"]
    assert [(b.table, b.columns) for b in game.bindings] == [("d.products", ["game_id"])]
    # A candidate without it is flagged.
    lost = merged.model_copy(
        update={
            "concepts": [c for c in merged.concepts if c.name != "game"]
            + [game.model_copy(update={"bindings": []})]
        }
    )
    assert dropped_bindings(merged, lost) == ["dropped game d.products(game_id)"]


def test_an_empty_published_label_takes_the_analysis_label():
    active = knowledge(PUBLISHED, label="")
    fresh = knowledge(PUBLISHED, label="헬스 스냅샷")
    merged = replace_source(active, fresh, "s")
    assert [t.label for t in merged.tables if t.id == HEALTH] == ["헬스 스냅샷"]


def test_a_stated_reference_the_reanalysis_drops_is_held_unless_read_otherwise():
    from core.knowledge.stability import blocking_drops

    owner = column("owner_id", "string", "identifier")
    tables = [devices(), health(), logs().model_copy(update={"columns": [*logs().columns, owner]})]
    with_owner = [
        *PUBLISHED,
        Concept(name="owner", label="소유자", identifiers=[f"{LOGS}.owner_id"]),
        Concept(name="team", label="팀", identifiers=[f"{HEALTH}.id"]),
    ]

    def known(concepts):
        made = snapshot(
            tables,
            [joined()],
            schema_version=3,
            identifier_format="scoped-v1",
            identifier_manifest="reviewed-manifest",
        )
        return derive_concepts(
            made.model_copy(update={"concepts": concepts, "analysis_runs": ["r"]})
        )

    active = known(with_owner)
    # The re-analysis claims no concept on owner_id: held.
    fresh = known([c for c in with_owner if c.name != "owner"])
    merged = derive_concepts(replace_source(active, fresh, "s"))
    [owner_c] = [c for c in merged.concepts if c.name == "owner"]
    assert owner_c.identifiers == [f"{LOGS}.owner_id"]
    assert blocking_drops(active, merged) == []
    # Read as another concept: that reading stands, the column never claimed twice.
    reread = known(
        [
            *(c for c in with_owner if c.name != "owner"),
            Concept(name="person", label="사람", identifiers=[f"{LOGS}.owner_id"]),
        ]
    )
    merged = derive_concepts(replace_source(active, reread, "s"))
    holders = [c.name for c in merged.concepts if f"{LOGS}.owner_id" in c.identifiers]
    assert len(holders) == 1


def test_a_held_identity_on_a_unique_set_is_not_taken_by_the_key():
    users = table(
        "d.users",
        [column("id", "string", "identifier"), column("userid", "string", "identifier")],
        role="dimension",
        key_columns=["id"],
        key_verified=True,
        unique_sets=[["userid"]],
        rows=10,
    )
    events = table(
        "d.events",
        [column("event_id", "string", "identifier"), column("userid", "string", "identifier")],
        key_columns=["event_id"],
        key_verified=True,
        rows=100,
    )
    by_userid = join("d.events", "d.users", ("userid", "userid")).model_copy(
        update={"coverage": 1.0, "parent_unique": True}
    )

    def known(claims):
        made = snapshot(
            [users, events],
            [by_userid],
            schema_version=3,
            identifier_format="scoped-v1",
            identifier_manifest="reviewed-manifest",
        )
        concepts = [Concept(name="user", label="사용자", identifiers=claims)]
        return derive_concepts(
            made.model_copy(update={"concepts": concepts, "analysis_runs": ["r"]})
        )

    active = known(["d.users.userid", "d.events.userid"])
    fresh = known(["d.users.id", "d.users.userid", "d.events.userid"])
    merged = derive_concepts(replace_source(active, fresh, "s"))
    [user] = merged.concepts
    assert [(b.table, b.columns) for b in user.bindings if b.identity] == [("d.users", ["userid"])]
    assert next(b for b in user.bindings if b.table == "d.events").aligned
